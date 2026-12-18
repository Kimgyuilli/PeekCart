# ADR-0054: 측정 환경의 MySQL 은 전용 노드에 두고 order 는 둘로 늘린다

- **Status**: Accepted
- **Date**: 2026-12-19
- **Deciders**: Kimgyuilli (2026-12-19, D-128 P10 선택지 질문)
- **관련 Phase**: Phase 6

## Context

2026-12-18 D-128 P6 은 초당 170건 유입에서 통과하지 못했다. 원인은 처리 로직이 아니라 용량이었다. 부하 구간(`s3/c0/s1-cpu.tsv`,
load_start~load_end)에서 MySQL 은 1.93코어, order 는 1.74코어를 썼고 둘 다 상한 2코어에 닿았다.

- P7(#300)이 MySQL CPU 를 주문당 문장 종류별로 나눴다. 낭비는 약 9.5%였다. 멱등 존재 확인 SELECT 와 풀이 보내는 `SET autocommit` 이다.
- P8(#301) · P9(#302)가 그 둘을 없앴다. 같은 처리율(초당 약 80건)의 로컬 재측정에서 주문당 문장 수는 42.5 에서 32.0 으로,
  MySQL net CPU 는 10.04ms 에서 8.87~9.13ms 로 줄었다(`loadtest/reports/2026-12-19/d128-cost-r{5,6}/`, D-128 §7.3).
- GKE 로 옮기면 주문당 MySQL 15.6~16.9ms 이고, 초당 170건에 2.66~2.87코어다. 여유 20% 를 두면 3.3~3.6코어다.
- MySQL 은 데이터 노드(e2-standard-4, 할당 가능 3920m)에 Kafka(부하 구간 0.41코어)와 Redis 와 함께 있다. 3코어를 넘게 쓰면 한
  노드에 들어가지 않는다.
- order 는 Pod 하나가 동기 주문 생성과 예약 결과 소비를 함께 한다. 상한 2코어에서 스로틀 비율 0.235 였다.

[ADR-0027](0027-mysql-cpu-limit-baseline.md) 이 MySQL CPU 상한 2000m 을 정했다. 그 값은 base 와 운영 overlay 의 값이고, 측정 overlay 는
그 위에서 측정 조건을 바꿔 왔다(`gke-d002bc` 500m, `gke-d002bc-mysql-2000m`).

## Decision

측정 overlay(`gke-d078-contention`, 그 위의 `gke-d129-payment`)에만 적용한다. base 와 운영 overlay 는 ADR-0027 그대로다.

- **(D1) MySQL 전용 노드**: 노드 역할 `db` 를 더한다. MySQL 만 `peekcart.io/role=db` 노드에 두고, Kafka · Redis 는 `data` 에 남는다
  (`k8s/components/role-placement`). 세션은 노드 풀 `db-pool`(`e2-standard-4` 1대, 라벨 `peekcart.io/role=db`)을 더 만든다.
- **(D2) MySQL 자원**: 상한 3500m, 요청 3000m 이다. 상한은 초당 170건 추정치 2.66~2.87코어에 약 20% 를 더한 값이다. 요청은 노드의
  시스템 Pod 몫을 남기고 MySQL 몫을 보장한다. 메모리는 ADR-0027 그대로(요청 512Mi, 상한 1Gi)다.
- **(D3) order 둘**: order replica 를 2로 둔다. 두 Pod 모두 sync 노드에 있다. Pod 당 상한(2000m)과 풀 크기는 그대로다. 풀 합은
  `scripts/tests/test_connection_budget.py` 가 MySQL `max_connections` 300 안인지 본다(order 두 Pod 에 31씩, 합 156).
- **(D4) 확인**: 러너는 gateway · user 의 CPU 도 뜨고, `d128-judge.py` 는 노드별 부하 구간 CPU 합을 낸다. 다음 P6 에서 아래를 본다.
  - MySQL 이 D-128 §4.4 경계(스로틀 0.05, PSI 0.10, 상한의 90%) 안인가.
  - order 두 Pod 의 스로틀이 경계 안인가.
  - sync 노드 합이 할당 가능 3920m 의 90% 아래인가. P6 에 gateway CPU 원자료가 없어 지금은 이 값을 모른다.

경계를 넘으면 그 결과로 다음 결정을 한다. 이 ADR 의 값을 결과를 보고 조용히 고치지 않는다.

## Alternatives Considered

### Alternative A: 데이터 노드를 e2-standard-8 로 키운다
- **장점**: 노드 수가 그대로다. 매니페스트 변경이 MySQL 상한 하나로 끝난다.
- **단점**: MySQL 과 Kafka 가 한 노드에서 CPU 를 다툰다. 커밋 지연이 늘어도 MySQL 때문인지 브로커 때문인지 가를 수 없다.
- **기각 사유**: 역할별 배치(D-128 §4.3)는 노드 경합이 다른 역할에 옮겨 가지 않게 하려고 만들었다. 같은 노드에 두 공유 자원을
  키워 두는 것은 그 원칙과 맞지 않는다.

### Alternative B: 자원은 그대로 두고 목표 처리율을 낮춘다
- **장점**: 비용이 그대로다.
- **단점**: 상한 2코어로 여유 20% 를 두면 초당 약 100건이다. D-124 W 의 초당 170건 기준과 달라진다.
- **기각 사유**: 측정 목표를 용량에 맞춰 바꾸는 것이다. D-128 이 묻는 것은 초당 170건에서 사가 소비가 따라가는가이다.

### Alternative C: order Pod 상한을 3코어로 올린다
- **장점**: replica 수가 그대로라 하네스 집계가 바뀌지 않는다.
- **단점**: sync 노드에 gateway 2개 · user · order 가 함께 있다. 한 Pod 가 3코어를 쓰면 노드 여유가 거의 없다.
- **기각 사유**: Pod 하나에 몰리는 부하를 나누지 않는다. 리스너와 요청 처리도 한 JVM 안에서 계속 다툰다.

## Consequences

### 긍정적 영향
- MySQL 의 CPU 가 다른 Pod 의 영향을 받지 않는다. P6 의 커밋 · 잠금 지표를 MySQL 몫으로 읽을 수 있다.
- order 의 동기 요청과 예약 결과 소비가 두 JVM 으로 나뉜다. `stock.reservation.result` 3파티션이 두 Pod 에 나뉜다.

### 부정적 영향 / 트레이드오프
- 세션 단가가 노드 1대(시간당 약 $0.19)만큼 오른다. D-129 §5.2 의 예상 비용을 다시 계산한다.
- 측정 환경의 MySQL 은 운영 overlay(ADR-0027, 2000m)와 다르다. 측정 결과를 운영 용량으로 옮길 때는 이 차이를 적는다.
- order 가 둘이라 order 쪽 Pod 별 지표(J4 · 리스너 타이머)가 두 줄이 된다. 하네스는 이미 Pod 마다 뜬다.

### 후속 결정에 미치는 영향
- 운영 overlay 의 MySQL 자원은 이 ADR 이 정하지 않는다. 측정 결과가 나오면 ADR-0027 을 이을 새 ADR 에서 정한다.
- sync 노드가 경계를 넘으면 gateway 와 order 를 나누는 배치를 새로 정한다.

## References
- [ADR-0027](0027-mysql-cpu-limit-baseline.md) · [ADR-0052](0052-order-created-partitions-and-consumer-concurrency.md)
- `docs/plans/D-128.md` §6.4(P7) · §7(P8 · P9 · P10) · `docs/plans/D-129.md` §5
- `loadtest/reports/2026-12-18/s3/c0/s1-cpu.tsv` · `loadtest/reports/2026-12-19/d128-cost-r5` · `d128-cost-r6`
