# ADR-0052: order.created 를 6파티션으로 늘리고 사가 소비 동시성을 파티션 수에 맞춘다

- **Status**: Accepted
- **Date**: 2026-12-16
- **Deciders**: Kimgyuilli
- **관련 Phase**: Phase 6

## Context

D-128 P4 세션(2026-12-15, `docs/plans/D-128.md` §4.9)에서 초당 170건 주문의 사가 소비가 모든 업무 group 에서 밀렸고, 처리 상한
판정(R2)은 모든 group 이 "리스너 시간이 상한" 이었다. 리스너 동시성은 어디에도 설정이 없어 컨테이너마다 1이다.

| group | 토픽 파티션 | 소비 스레드 | 레코드당 리스너 시간 | 처리 상한(초당) |
|---|---|---|---|---|
| product `order.created` | 3 | 3(replica 3 × 1) | 18.2ms(contend) · 20.3ms(spread) | 164.7 · 147.9 |
| payment `order.created` | 3 | 1 | 15.2ms · 15.6ms | 66.0 · 64.0 |
| order `stock.reservation.result` | 3 | 1 | 15.5ms(spread) | 64.3 |
| payment `stock.reservation.result` | 3 | 1 | 14.1ms · 14.7ms | 71.1 · 68.2 |

D-128 §4.4 의 P5 선택표는 여유 기준을 초당 204건(170 × 1.2)으로 두고, 동시성을 파티션 수까지 올려도 모자라면 레코드당 비용을 줄이고,
코드로 줄일 몫이 모자라면 파티션을 늘린다(키 배치가 바뀌므로 ADR 먼저).

- product: 이미 스레드 = 파티션이다. 레코드당 14.7ms(3 × 1000 ÷ 204) 이하가 되려면 3.5~5.6ms 를 줄여야 한다. 코드로 줄일 몫은 재고
  SELECT 중복(약 0.7ms)과 트랜잭션당 `SET autocommit` 2회(레코드당 약 1.3ms)로 약 2ms 다. 모자라서 파티션 증설이다.
- order `stock.reservation.result`: 동시성 3이면 상한 193건이고 0.84ms 를 줄이면 된다. `SET autocommit` 제거(약 1.0ms)로 닿으므로
  비용 축소와 동시성 3 이다.
- payment `stock.reservation.result`: 동시성 3이면 상한 204.5건(spread 중앙)으로 기준을 넘는다. 동시성 3 이다.

키는 모든 사가 토픽에서 orderId(outbox `aggregateId`)이고 `order.created` 는 주문마다 한 건이다.

## Decision

**`order.created` 를 6파티션으로 늘리고, 사가 업무 리스너의 소비 동시성을 그 서비스가 맡는 파티션 수에 맞춘다.**

- **(D1) 파티션**: `order.created` 3 → 6. `stock.reservation.result` 등 다른 사가 토픽은 3 으로 둔다.
- **(D2) 동시성**: 업무 리스너 컨테이너 팩토리에 group 별 동시성을 둔다.
  - product `order.created`: replica 3 × 2 = 6.
  - payment `order.created`: 6. payment 는 replica 1 이다. 파티션 6 기준 상한은 약 396건으로 비용 축소가 필요 없다.
  - payment `stock.reservation.result` · order `stock.reservation.result`: 3.
  - 그 밖의 리스너는 1 그대로다. 유입이 사가 경로만큼 크지 않다.
- **(D3) 커넥션 풀**: 서비스의 Hikari 풀은 "업무 리스너 스레드 합 + outbox poller + 스케줄 풀 + 커넥션을 잡는 작업자" 이상이어야 한다.
  풀 크기는 구현 PR 에서 이 식과 P4 의 점유 시간으로 정하고, 서비스 풀 합이 MySQL `max_connections`(151)의 여유 안인지 같이 적는다.
- **(D4) 늘리는 방식**: 선언(`OrderKafkaConfig` 의 `TopicBuilder`, 배포 전 토픽 생성 정본, 토픽 상태 가드)을 한 번에 바꾼다. 이미 있는
  브로커에서는 파티션을 늘리기만 하고 줄이지 않는다.

## Alternatives Considered

### Alternative A: product replica 를 6으로 늘린다
- **장점**: 파티션 6 에 Pod 6개로 스레드당 노드 자원이 늘어난다.
- **단점**: Pod 마다 커넥션 풀 · JVM 메모리가 붙는다. P4 에서 product Pod 의 스로틀 · PSI 는 0 에 가까웠다. 병목은 CPU 가 아니라
  커밋 대기라 Pod 를 늘려도 스레드를 늘리는 것과 효과가 같다.
- **기각 사유**: 같은 처리 상한을 더 많은 자원으로 얻는다.

### Alternative B: `order.created` 는 3으로 두고 레코드당 비용만 줄인다
- **장점**: 토픽 · 키 배치가 그대로다.
- **단점**: 줄일 수 있는 몫(약 2ms)이 필요한 양(3.5~5.6ms)에 모자란다. 커밋 1회(5.5~7.3ms)가 레코드 시간의 큰 몫이고 내구성
  설정(`sync_binlog=1`, `innodb_flush_log_at_trx_commit=1`)은 낮추지 않는다.
- **기각 사유**: 기준을 넘지 못한다.

### Alternative C: 모든 사가 토픽을 6으로 늘린다
- **장점**: 결과 토픽도 여유가 커진다.
- **단점**: `stock.reservation.result` 는 동시성 3과 비용 축소로 기준을 넘는다. 필요 없는 토픽까지 키 배치를 바꾼다.
- **기각 사유**: 측정이 요구하지 않는다.

## Consequences

### 긍정적 영향
- product `order.created` 상한이 약 295건(6 × 1000 ÷ 20.3ms), payment 가 약 396건이 된다.
- 동시성이 설정으로 드러나 다음 측정에서 스레드 수를 코드로 확인할 수 있다.

### 부정적 영향 / 트레이드오프
- 파티션을 늘린 뒤 들어온 `order.created` 는 같은 orderId 라도 이전과 다른 파티션에 갈 수 있다. 주문마다 한 건이라 순서 문제는 없지만,
  늘리는 순간 처리 중이던 레코드가 있으면 그 주문은 옛 파티션에서 마저 처리된다.
- payment 한 Pod 안의 사가 업무 리스너(`order.created` · `stock.reservation.result`) 스레드가 2개에서 9개가 된다. 같은 orderId 의 `order.created` 와 `stock.reservation.result` 는 원래
  다른 스레드에서 돌았으므로 새로운 동시성 종류는 아니다. 커넥션 풀은 D3 으로 맞춘다.
- 같은 상품 경합의 상한은 파티션과 무관하다([ADR-0051](0051-inventory-conditional-update.md) 의 커밋 시간 경계).

### 후속 결정에 미치는 영향
- `SET autocommit` 제거(order `stock.reservation.result` 비용 축소)는 order 풀의 autocommit 을 끄는 것이다. 끈 풀에서는 트랜잭션
  밖 쓰기가 반납 때 롤백되므로 DB 쓰기는 트랜잭션 안에서만 해야 한다. order 운영 코드의 쓰기는 이미 모두 트랜잭션 안에 있다(ShedLock 은
  자체 트랜잭션, outbox poller · 정리 스케줄러 · 타임아웃 스케줄러는 `@Transactional` 경계). 트랜잭션 밖에서 쓰던 것은 시험 fixture 다.
- D-128 P6 와 D-129 세션의 payment 이미지는 이 동시성을 포함한다. D-129 §P14 의 before/after 이미지를 다시 정의한다.

## References
- `docs/plans/D-128.md` §4.4(P5 선택표) · §4.9(P4 결과) · §5(P5 선택)
- `order-service/src/main/java/com/peekcart/order/infrastructure/kafka/OrderKafkaConfig.java`(토픽 선언)
- `scripts/deploy-overlay.sh`(토픽 사전 생성), `scripts/kafka-topic-state-guard.py`
- [ADR-0051](0051-inventory-conditional-update.md)

## Update Log

- 2026-12-17(정정 기준 main `b1924e96`): 후속 결정의 "트랜잭션 밖 DB 쓰기(ShedLock, outbox poller, 정리 스케줄러, order 타임아웃 스케줄러
  등)를 먼저 트랜잭션 안으로 옮겨야 한다" 를 고쳤다. ShedLock 6.3.1 은 문장마다 자체 `DataSourceTransactionManager` 의 `REQUIRES_NEW`
  트랜잭션을 쓰고(jar 역어셈블), 나머지 쓰기는 리포지터리 · 서비스의 `@Transactional` 안에서 나간다. order-service 시험 448건을
  DataSource 계측으로 돌려 autocommit 모드로 나간 운영 코드 쓰기가 0건임을 확인했다. 트랜잭션 밖에서 나가는 것은 운영 코드의 읽기와 시험
  fixture 의 쓰기였다(`docs/plans/D-128.md` §5.6). 결정은 바뀌지 않는다.
- 2026-12-17(구현 PR-B4, 기준 main `b6be3375`): D3 의 "서비스 풀 합이 MySQL `max_connections`(151)의 여유 안인지" 를 대조했더니 맞지
  않았다. D3 식으로 정한 풀(order 31 · product 17 · payment 33 · notification 11 · user 10)은 측정 overlay 에서 평시 125 로 151 안이지만,
  gke overlay 는 order HPA 상한 3 때문에 평시 164 로 151 을 넘고, 롤링 배포 때 Deployment 마다 Pod 하나가 더 뜨는 몫(102)을 더하면 266
  이다. 사용자 결정(2026-12-17)으로 `max_connections` 를 예산에서 정한 300 으로 명시했다(`k8s/base/infra/mysql/mysql.yml`). 풀 식과
  동시성 결정은 바뀌지 않는다. D3 식을 적용하며 정한 해석: outbox poller 는 스케줄 풀의 잡이라 스케줄 풀 항에 들어 있고, 한 스레드가
  커넥션 둘을 잡는 경로(트랜잭션 안의 REQUIRES_NEW, 같은 메서드의 `@Transactional` 과 `@SchedulerLock`)는 그 수만큼 더하며, 동기 요청
  수요는 "커넥션을 잡는 작업자" 항이다. 값과 근거는 `docs/plans/D-128.md` §5.7 이다.
