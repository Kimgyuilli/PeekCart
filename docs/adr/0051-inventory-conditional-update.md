# ADR-0051: 재고 차감 · 반환을 조건부 원자 UPDATE 로 한다

- **Status**: Partially Superseded by ADR-0053
  - 무효화 범위: D7 의 되돌림 조건 중 기준값("P4 의 20.92ms 보다 큼"). P6 이미지에 ADR-0052 의 동시성이 함께 들어가 그 비교가 두
    변경의 합을 본다(D-128 P6, 2026-12-18). 되돌림은 같은 세션에서 이 ADR 만 다른 두 이미지의 spread 비교로 정한다. 정합성
    조건과 DB 비용 측정 항목은 그대로다.
- **Date**: 2026-12-16
- **Deciders**: Kimgyuilli (2026-12-16, D-128 P5 질문)
- **관련 Phase**: Phase 6

## Context

[ADR-0025](0025-inventory-concurrency-control.md) 는 재고 동시성 제어를 `Inventory.@Version`(낙관적 락) 하나로 정하고, 충돌은
jitter 를 가진 재시도로 흡수하게 했다. 비관적 락(대안 C)은 유보하고 승격 게이트를 남겼다.
[ADR-0048](0048-inventory-pessimistic-lock-promotion-gate.md) 이 그 게이트를 "contend 유효 run 2개 이상의 DLQ/주문 중앙값 0.15%
초과" 로 정했다. 낙관락 충돌률은 게이트에 넣지 않았다. 근거(D5)는 "흡수된 충돌의 비용은 지연이고, 그 지연은 사가 왕복을 정하는
outbox 폴링보다 한 자리 작다" 였다.

D-128 P4 세션(2026-12-15, `docs/plans/D-128.md` §4.9)의 contend(주문 전부가 상품 1개, 초당 170건) 3회를 이 두 ADR 에 대면 다음과 같다.

- **게이트 지표는 미달이다.** DLQ/주문이 c1 0.088% · c2 0.029% · c3 0.049% 로 중앙값 0.049% 다.
- **D5 의 전제는 뒤집혔다.** ADR-0048 당시에는 outbox 발행 대기가 사가 왕복을 정했다(2026-10-26 세션 p99 136~146초). [ADR-0049](0049-outbox-cycle-batched-publish-record.md)
  뒤 발행 대기는 p50 0.57~0.85초다. 재시도 대기(1 · 5 · 30초, ±50%)는 이제 발행보다 한 자리 크다.
- **재시도 대기가 contend 소비의 주 병목이다.** product 레코드 1건의 주기 중앙값이 71.19ms 이고 리스너 처리는 18ms 다. 정지 비율
  0.52~0.64, 재시도 몫 84% 로 재시도 대기가 확정됐다(spread 주기 20.92ms). lag 0 까지 contend 141~180초 · spread 103~129초,
  사가 왕복 p95 는 contend 132~170초 · spread 99~120초다.

결함은 처리량보다 재시도가 소비 스레드 안에서 잠든다는 데 있다(`ProductKafkaConfig` 의 `JitteredSequenceBackOff(0.5, 1s, 5s,
30s)`, AckMode RECORD). 같은 상품에서 충돌하면 그 파티션의 다른 상품 주문까지 수 초 멈춘다. 충돌은 장애가 아니라 정상적인 쓰기
경합이므로 재시도가 아니라 DB 가 줄을 세워야 한다. 같은 run 에서 MySQL 은 CPU 1.28/2코어, 스로틀 0.029 이하, PSI 0.090 이하였다.

코드 사실(2026-12-16, main `5cd3d587`):

- 예약은 consumer 의 트랜잭션 하나에서 돈다. 품목마다 재고를 두 번 읽고(선검사 `hasSufficientStock`, 차감 `decreaseStock`),
  `Inventory.decrease` 로 엔티티를 바꾼다. 버전 검사 UPDATE 는 커밋 직전 flush 에 나간다. 그 뒤 예약 원장과 outbox 를 저장한다.
- 재고를 더하는 경로는 `InventoryService.restoreStock` 하나로 모이고, 호출처는 해제 · 결제 실패 해제 · 환불 결과 · 승인 복구 ·
  lease 만료 sweep 다섯 곳이다. 모두 엔티티 변경과 `@Version` 을 쓴다.
- `InventoryJpaRepository` 에는 `@Modifying` 쿼리가 없다. 조건부 UPDATE 선례는 예약 원장 CAS(`StockReservationJpaRepository`)다.

## Decision

**재고 차감과 반환을 각각 한 문장의 조건부 원자 UPDATE 로 하고, 재고 행의 낙관락 충돌과 그 재시도를 없앤다.**

- 무효화 범위:
  - ADR-0025 D1 중 "`@Version` 이 재고 동시성 제어의 유일한 수단" 부분. D2(재시도 jitter)와 D3(소진분 DLQ)은 재고 밖의 일시 장애에
    그대로 남는다.
  - ADR-0048 D5 와, D5 를 근거로 충돌 비용을 게이트 밖에 둔 결정. DLQ/주문 0.15% 게이트는 재고 경로에서 충돌이 사라지므로 더 쓰지
    않는다.

- **(D1) 차감**: `UPDATE inventories SET stock = stock - :q, version = version + 1 WHERE product_id = :id AND stock >= :q`.
  바뀐 행이 0 이면 재고 부족이다. 읽고 쓰는 사이의 틈이 없어 충돌이 생기지 않고, 같은 행의 차감은 InnoDB 행 잠금으로 줄을 선다.
- **(D2) 반환**: `UPDATE inventories SET stock = stock + :q, version = version + 1 WHERE product_id = :id`. 바뀐 행이 0 이면 재고
  행이 없는 것이라 예외다.
- **(D3) 다품목**: 품목을 productId 오름차순으로 차감한다(교착 회피). 어느 품목이 0 행이면 그때까지 차감한 품목을 같은 트랜잭션에서
  D2 로 되돌린 뒤 실패 원장(재고 부족)과 outbox 를 남긴다. 예외로 롤백해 재시도로 수렴시키지 않는다. 결과(예약 또는 재고 부족)는
  첫 전달에서 정해진다.
- **(D4) 선검사 제거**: 재고 선검사 SELECT 는 D1 이 같은 판정을 원자적으로 하므로 없앤다. 품목당 재고 읽기 2회가 0회가 된다.
- **(D5) 엔티티의 역할**: `Inventory` 는 생성과 조회에 쓴다. 재고 불변식(음수 불가)은 D1 의 조건과 DB 가 지킨다. `@Version` 열은 두고
  D1 · D2 가 올린다. 엔티티 변경으로 재고를 쓰는 경로가 다시 생겨도 이 값으로 충돌을 잡는다.
- **(D6) 영속성 컨텍스트**: 조건부 UPDATE 는 `flushAutomatically = true` 로 앞선 변경을 먼저 내보낸다. 만료 예약 회수에서 원장 bulk
  UPDATE 가 직전 재고 변경을 flush 하지 않아 복구분이 유실된 전례가 있다(PHASE6 2026-11-16, PR #267). 반대로 D1 · D2 뒤에
  같은 트랜잭션이 `Inventory` 엔티티를 다시 읽으면 낡은 값이므로 `clearAutomatically` 도 함께 둔다.
- **(D7) 측정과 되돌림**: ADR-0048 D6 은 "C 의 DB 비용을 같은 시나리오로 잰 뒤 바꾼다" 였다. 이 ADR 은 측정 전에 바꾸므로 다음
  과금 세션(D-128 P6)에서 아래를 잰다. 판정은 세션 전에 D-129 §5 에 고정한다.
  - 정합성: D-131 x1(재고 소진) K1~K3 위반 0, 모든 run 의 음수 재고 0 과 재고 · 원장 불변식 diff 0.
  - DB 비용: contend · spread 의 유입 구간 MySQL CPU 평균, 스로틀, PSI, 레코드당 잠금 시간(`ps.tsv` lock_ps), sampler 의 잠금 대기.
    D-128 §4.4 의 MySQL 경계(스로틀 0.05, PSI 0.10, 한도의 90%)를 쓴다.
  - 되돌림: 정합성 위반이 하나라도 있으면 되돌린다. MySQL 이 경계를 넘고 spread 소비가 P4 보다 나빠지면(가장 느린 product Pod
    주기 중앙값이 P4 의 20.92ms 보다 큼) 되돌리고 보고한다. 되돌림은 이 ADR 을 Deprecated 로 바꾸고 ADR-0025 · ADR-0048 경로로
    돌아가는 것이다.

## Alternatives Considered

### Alternative A: 비관적 락 (ADR-0025 대안 C, `SELECT … FOR UPDATE`)
- **장점**: ADR-0025 가 적어 둔 승격 경로 그대로다. 엔티티로 재고를 바꾸는 코드를 유지한다.
- **단점**: 잠금을 조회 시점부터 커밋까지 쥔다. 조회 결과로 앱에서 판정한 뒤 엔티티를 바꾸므로 문장이 하나 더 들고 잠금 구간이 길다.
  같은 행의 처리 상한은 D1 보다 낮다.
- **기각 사유**: 같은 보장을 D1 이 문장 하나와 더 짧은 잠금으로 준다.

### Alternative B: ADR-0048 게이트를 따라 재고 경로는 두고 파티션 · 동시성만 늘린다
- **장점**: 정한 게이트를 그대로 지킨다. 재고 코드가 바뀌지 않는다.
- **단점**: contend 의 재시도 대기는 파티션 수와 무관하게 남는다. 충돌한 파티션은 다른 상품 주문까지 멈춘다.
- **기각 사유**: 게이트가 보지 않기로 한 비용(지연)이 지금 주 병목이고, 그 판단의 전제(D5)가 ADR-0049 뒤 성립하지 않는다.

### Alternative C: 재고 분할(한 상품의 재고를 여러 행으로 나눔)
- **장점**: 같은 상품의 처리 상한을 행 수만큼 올린다. 플래시 세일 시스템의 정석이다.
- **단점**: 재고 모델이 바뀐다(버킷 선택, 버킷 소진 시 재배치, 합계 조회). 지금은 상품 하나에 초당 몇 건을 받아야 한다는 요구가 없다.
- **기각 사유**: 요구 없이 들이면 쓰이지 않는 복잡도다. 아래 상한을 P6 에서 재고, 요구가 생기면 별도 ADR 로 다룬다.

### Alternative D: 같은 상품 예약을 묶어 한 트랜잭션으로 커밋(배치 소비)
- **장점**: 커밋 비용을 여러 주문이 나눠 같은 상품의 상한이 배치 크기만큼 오른다.
- **단점**: 실패 격리, 재전달 범위, DLQ 단위가 주문 하나에서 배치로 바뀐다. 사가 계약과 멱등 처리 전체를 다시 봐야 한다.
- **기각 사유**: C 와 같은 이유로 요구가 생기기 전에는 하지 않는다.

## Consequences

### 긍정적 영향
- 재고 경합이 재시도 · 소비 스레드 정지 · DLQ 를 만들지 않는다. 한 상품의 충돌이 같은 파티션의 다른 상품을 막지 않는다.
- 예약 1건의 재고 문장이 품목당 SELECT 2회 + UPDATE 1회에서 UPDATE 1회로 준다.
- 재고 부족 판정이 첫 전달에서 끝난다. 롤백 뒤 재시도로 수렴하던 경로가 없어진다.

### 부정적 영향 / 트레이드오프
- **같은 상품의 처리 상한은 커밋 시간에 묶인다.** 같은 행을 바꾸는 트랜잭션은 앞 트랜잭션의 커밋(binlog · redo fsync)이 끝나야
  잠금을 얻는다. P4 의 product 커밋 1회 서버 시간은 5.5~7.3ms(다른 커밋과 함께 줄을 선 값)였고, UPDATE 와 원장 · outbox insert,
  왕복을 더한 잠금 구간으로 추정한 상한은 초당 약 120~170건이다. 측정 overlay 의 contend(초당 170건)에 간신히 닿거나 모자랄 수 있다.
  이 값은 설계 경계이며 D-128 P6 에서 잰다.
- DB 비용을 측정하기 전에 바꾼다(D7). 되돌림 조건을 세션 전에 고정해 이 위험을 다룬다.
- 재고 불변식의 일부가 엔티티가 아니라 SQL 조건에 있다. 리포지터리 메서드 이름과 주석으로 규칙을 드러낸다.
- 재고 경로의 `cause="optimistic_lock"` 실패 수와 DLQ 는 0 이 된다. 예약 원장의 버전 충돌은 그대로 이 지표에 남는다.

### 후속 결정에 미치는 영향
- P6 에서 contend 상한이 요구에 모자라면 Alternative C(재고 분할)를 새 ADR 로 다룬다. 요구가 없으면 상한을 운영 지식으로 남긴다.
- 재고 동시성 시험(`InventoryConcurrencyTest`, `StockReservationLockBoundaryIntegrationTest`, `StockRetryLoadIntegrationTest`,
  `StockConflictRetryPolicyTest`)은 충돌을 전제로 한다. 구현 PR 에서 "충돌 없이 정합" 을 보는 시험으로 바꾼다.
- Layer 1(01 · 03 · 04 · 07)의 재고 동시성 서술은 구현 PR 에서 현재 상태로 고친다.

## References
- [ADR-0025](0025-inventory-concurrency-control.md) · [ADR-0048](0048-inventory-pessimistic-lock-promotion-gate.md) — 이 ADR 이 일부를 무효화한다
- [ADR-0049](0049-outbox-cycle-batched-publish-record.md) — 발행 대기가 줄어 ADR-0048 D5 의 전제가 바뀐 원인
- `docs/plans/D-128.md` §4.9(P4 결과) · §5(P5 선택)
- `loadtest/reports/2026-12-15/d128-judge.txt` · `loadtest/reports/2026-12-15/latency-summary.txt`
- `product-service/src/main/java/com/peekcart/product/application/StockReservationService.java` · `InventoryService.java`
