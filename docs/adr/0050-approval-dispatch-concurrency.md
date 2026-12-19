# ADR-0050: 결제 승인 dispatch 를 행 claim 으로 조정하는 작업 큐로 바꾼다

- **Status**: Accepted
- **Date**: 2026-12-15
- **Deciders**: 프로젝트 오너 (2026-12-15 D-129 범위 결정)
- **관련 Phase**: Phase 6

## Context

`ApprovalDispatchScheduler.dispatch` 는 ShedLock 실행 하나 안에서 후보를 for 루프로 한 건씩 처리한다. 한 건은 claim 트랜잭션
(행 잠금 → 취소 · 기한 검사 → CLAIMED 커밋), 트랜잭션 밖 PG 승인 호출 1회, 확정 트랜잭션(generation 확인 → 원장 · 결제 전이 ·
회신 Outbox)이다(ADR-0034 D3). 1회 실행은 `batch-size 20 × max-batches-per-run 5` = 최대 100건이고 끝나면 1초 쉰다
(`dispatch-interval-ms`, fixedDelay). PG 클라이언트의 connect · read 타임아웃은 각 10초다.

그래서 승인 처리량은 PG 호출 시간이 정한다. 건당 평균 시간이 t̄ 면 상한은 약 100 / (100·t̄ + 1초)다.

- PG 가 빠를 때(stub, t_ok 20~30ms): 초당 25~33건
- 클라이언트 타임아웃을 넘기는 호출이 1% 섞일 때: t̄ ≈ 0.13초라 초당 약 7건
- PG 호출 자체가 느릴 때: 상한이 1/t 로 떨어진다. 실제 Toss 승인 호출 지연은 잰 적이 없다(D-064 증적은 재고 보호를 포함한
  4초만 남겼다)

PG 가 느려지는 것은 외부 장애로 실제로 일어나는 일이다. 그때 느린 호출 하나가 뒤에 선 승인 전체를 막는다. 사용자는 접수 응답
(202)을 먼저 받으므로 요청 지연으로는 보이지 않고, READY backlog 와 승인 완료 지연으로 쌓인다. 막힘이 예약 만료(30분)를 넘기면
승인은 PG 호출 없이 기한 초과 실패로 닫힌다. payment Pod 를 늘려도 `@SchedulerLock(name = "approvalDispatchJob")` 때문에 실행은
한 Pod 에서만 돈다.

원인은 작업 분배를 ShedLock 으로 하고 있다는 데 있다. ShedLock 은 "인스턴스 중 하나만 돌아야 하는 잡" 을 위한 도구다. 작업 큐에
쓰면 분배 단위가 실행 전체가 되어 처리가 순차가 된다. 한편 행 단위 안전은 이미 ShedLock 이 아니라 행 잠금, 상태 검사, generation
이 맡고 있다. 두 스레드가 같은 주문을 동시에 claim 해도 하나만 이긴다
(`ApprovalDispatchIntegrationTest.concurrentDispatchClaimsHaveOneOwner`).

같은 모양의 문제가 D-024 에 있었다. 스케줄러 풀이 1일 때 긴 잡 하나가 outbox 발행까지 멈췄고, 풀을 4로 늘려 잡 사이의 막힘을
풀었다. 이번 막힘은 잡 하나 안에서 건 사이에 생기므로 풀 크기로는 풀리지 않는다. ADR-0034 는 "broker/dispatcher 지연이 결제
지연에 더해진다" 고 적었지만 dispatcher 의 동시성은 정하지 않았다.

## Decision

> D-129 PR-B 에서 구현과 통합 테스트로 Accepted. N 기본값은 4 이고 D-129 S0 실측으로 다시 확인한다.

1. 승인 dispatch 를 **행 claim 으로 조정하는 작업 큐**로 바꾼다. 인스턴스마다 작업자 N 개가 각자 다음을 반복한다.
   - claim 트랜잭션: 다음 후보 1건을 `FOR UPDATE SKIP LOCKED` 로 잠근다 → 취소 · 기한을 검사한다 → CLAIMED 를 커밋한다.
     다른 작업자나 회신 consumer 가 잠근 행은 기다리지 않고 건너뛴다. claim 트랜잭션의 격리 수준은 READ COMMITTED 다.
     REPEATABLE READ 의 범위 잠금 조회는 gap lock 으로 회신 consumer 의 전이와 신규 접수 INSERT 를 막는다(아래 확인 결과)
   - 트랜잭션 밖에서 PG 승인을 1회 호출한다
   - 확정 트랜잭션: generation 을 확인하고 전이와 회신 Outbox 를 커밋한다
   - 후보가 없으면 `dispatch-interval-ms` 만큼 쉬고 다시 본다. 후보가 있는 동안에는 쉬지 않는다
2. 승인 dispatch 에서 ShedLock 을 뺀다. 인스턴스 사이의 조정은 행 claim 이 맡는다. 작업자는 스케줄러 풀이 아니라 전용 스레드에서
   돌고, 수명은 애플리케이션 수명에 묶는다. 자율 writer 이므로 `app.scheduling.enabled` 를 따른다(ADR-0029).
3. 행 단위 절차는 ADR-0034 D3 그대로다. 바뀌는 것은 claim 의 대상 선택뿐이다. "조회한 주문을 잠근다" 에서 "잠기지 않은 다음
   후보를 잠근다" 로 바뀐다.
4. 기한이 지난 WAITING_STOCK(PG 없이 실패로 닫는 후보)도 같은 작업자가 처리한다. READY 와 같은 쿼리의 OR 조건으로 두지 않고
   상태별 범위로 나눠 조회한다. READY 는 `idx_payment_approvals_status_requested (status, requested_at)` 를 앞에서부터 읽는다.
   기한 지난 WAITING_STOCK 은 새 인덱스 `idx_payment_approvals_status_deadline (status, dispatch_deadline)`(V18)의 범위로 읽는다.
   `(status, requested_at)` 로 찾으면 기한이 남은 대기 행을 매 조회마다 모두 훑는다. 작업자는 한 단계에서 두 종류를 하나씩 처리해
   어느 쪽도 굶지 않는다.
5. N 은 `app.payment.approval.dispatch-concurrency`(`@Min(1)`, 기본 4)다. 동작 정책이라 base `application.yml` 이 소유한다
   (ADR-0007). 후보가 없을 때 쉬는 시간은 기존 `dispatch-interval-ms` 를 쓴다.
6. 종료: 종료 신호를 받으면 새 claim 을 멈추고, 진행 중 호출은 종료 유예(`spring.lifecycle.timeout-per-shutdown-phase`) 안에서
   마무리한다. 마치지 못한 건은 CLAIMED 로 남아 기존 lease 회수와 조회 확정 경로로 닫힌다. 작업자 스레드는 daemon 이다.
7. 바꾸지 않는 것: 원장당 PG 승인 호출 1회, 결과 불명은 조회로만 닫음(ADR-0023 D5, ADR-0034 D3), 안정 멱등키, generation
   으로 늦은 확정 무효화, 같은 주문의 회신 · 만료 · dispatcher 경쟁을 행 잠금으로 직렬화.

처리량 상한은 후보가 있는 동안 약 N / t̄ 다. 앞의 예(t̄ ≈ 0.1초)에서 N 4 면 초당 약 40건이다. 느린 호출 하나는 작업자 하나만
붙잡는다.

### N 을 고르는 근거

- DB 커넥션: payment-service 는 Hikari 기본 10 이다. 작업자는 PG 호출 중 커넥션을 잡지 않고 claim 과 확정의 짧은 트랜잭션에만
  잡는다. 같은 풀을 Kafka 리스너, outbox poller, 다른 스케줄 잡(풀 4)이 함께 쓴다.
- PG 한도: Toss 쪽 동시 호출 한도는 확인하지 않았다. 429 는 TRANSIENT 로 분류되고 승인은 재호출하지 않으므로, 429 를 받은
  주문은 UNRESOLVED 로 남아 조회 확정 경로로만 닫힌다. 동시 호출 수는 인스턴스 합계 N × replicas 다.
- 처리량: 위 식에 D-129 S0 에서 잰 t_ok 를 넣어 필요한 유입을 넘는 가장 작은 N 을 고른다.

### 확인 결과 (D-129 PR-B)

- 실측(MySQL 8.0.46, 2026-12-15, `docs/plans/D-129.audit.md`): REPEATABLE READ 에서 READY claim 은 gap lock 으로 더 오래된
  대기 행의 WAITING_STOCK → READY 전이를 막았다. 기한 지난 대기를 `(status, requested_at)` 로 찾는 claim 은 대기 행 전이 전부와
  신규 접수 INSERT 까지 막았다. READ COMMITTED 에서는 모든 조합에서 막힌 작업이 없었고, 작업자끼리는 격리 수준과 무관하게 서로
  막지 않았다. 그래서 Decision 1 · 4 를 위처럼 정했다.
- 통합 테스트(`ApprovalDispatchWorkersIntegrationTest`)가 실제 claim 트랜잭션을 연 채 회신 전이(더 오래된 대기 포함) · 신규 접수
  · 주문 취소가 5초 안에 끝나는지 본다. READ COMMITTED 를 빼면 실패하고, `SKIP LOCKED` 를 빼면 건너뛰기 시험이 실패한다.
- `SKIP LOCKED` 는 이 저장소에서 처음 쓴다. MySQL 8.0 기능이고 운영과 테스트 모두 8.0 이다. READ COMMITTED 쓰기는 binlog 가
  ROW 형식이어야 하며, MySQL 8.0 기본값이 ROW 이고 이 저장소는 그 값을 바꾸지 않는다.

## Alternatives Considered

### Alternative A: PG 타임아웃 단축

- **장점**: 설정 하나만 바꾼다.
- **단점**: 막히는 시간만 줄고 순차는 그대로다. PG 호출 자체가 느린 장애에는 효과가 없다. 실제로 오래 걸리는 정상 승인을
  UNRESOLVED 로 밀어내 조회 확정 부담을 늘린다. 타임아웃은 환불과 같은 클라이언트를 쓰므로 환불 claim-lease 산식도 함께 흔든다.
- **기각 사유**: 원인(순차)을 건드리지 않는다.

### Alternative B: payment Pod 증설

- **장점**: 코드 변경이 없다.
- **단점**: ShedLock 때문에 실행은 한 Pod 에서만 돈다.
- **기각 사유**: 처리량이 늘지 않는다.

### Alternative C: ShedLock 을 유지하고 실행 안에서 permit N 개로 병렬 처리

- **장점**: 후보 조회 쿼리와 잠금 방식을 바꾸지 않는다.
- **단점**: 실행이 진행 중 호출을 기다리면 느린 호출 하나가 실행 전체를 붙잡아 막힘이 실행 단위로 돌아온다. 기다리지 않으면
  작업이 잠금 밖으로 새어 ShedLock 이 더는 아무것도 보호하지 않는다. 어느 쪽이든 작업 분배를 싱글턴 잡 도구로 하는 원인은 남는다.
- **기각 사유**: 잘못된 조정 도구를 바깥에서 감싸는 우회다.

### Alternative D: 배치마다 병렬 처리 후 완료 대기

- **장점**: 실행의 수명이 ShedLock 잠금 안에 갇혀 추론이 쉽다.
- **단점**: D-129 지연 혼합(느린 성공 2% · 타임아웃 초과 0.5%)에서 batch 20 · N 4 면 배치의 약 10%가 타임아웃 호출을 품고
  10초씩 걸려 상한이 초당 약 15건이다.
- **기각 사유**: 고치려는 막힘이 배치 단위로 돌아온다.

## Consequences

### 긍정적 영향

- 느린 PG 호출 하나가 점유하는 것은 작업자 하나다. 나머지 N−1 개는 계속 진행한다.
- payment replica 를 늘리면 처리량도 늘어난다. 인스턴스 사이의 조정이 행 claim 이기 때문이다.
- 행 단위 안전 절차가 그대로라 기존 fence · generation 테스트가 계속 근거가 된다.
- 승인 dispatch 의 `lock-at-most-for` 와 1회 실행 최악 시간의 불일치(100건 × 20초 = 2,000초 > 10분)가 사라진다. 실행 단위
  잠금이 없기 때문이다.

### 부정적 영향 / 트레이드오프

- 후보가 없을 때 작업자 N 개가 각자 `dispatch-interval-ms` 마다 조회한다. 인스턴스당 조회 수가 지금의 N 배다.
- Pod 가 죽으면 진행 중 호출만큼(최대 N) CLAIMED 가 남는다. 지금은 최대 1건이다. 기존 lease 회수와 조회 확정 경로로 닫히므로
  새 복구 경로는 필요 없다.
- 동시 PG 호출이 늘어 PG 쪽 429 위험이 커진다(N 을 고르는 근거 참고).
- claim 트랜잭션만 격리 수준이 READ COMMITTED 로 다르다. 이 트랜잭션 안의 결제 조회는 매 문장 최신 커밋을 본다. claim 판단은
  잠근 원장 행과 그 시점의 결제 상태만 쓰므로 반복 읽기 일관성에 기대지 않는다(확인 결과 참고).
- 승인 원장에 보조 인덱스가 하나 늘어 상태 전이마다 갱신할 인덱스가 하나 늘었다(V18).

### 후속 결정에 미치는 영향

- 환불 dispatcher(`RefundDispatcher`)도 ShedLock + for 루프의 같은 구조다. 같은 결함이므로 같은 방식으로 고친다(D-129 PR-C).
  환불은 claim-lease 가 안전 불변식(재호출 전 lease 만료 금지)이라 그 검증을 유지한 채 옮긴다.
- 승인 reconciliation 은 ShedLock 잡으로 남는다. 그 `lock-at-most-for`(10분)도 1회 실행 최악 시간보다 짧다. 환불은 이 관계를
  부팅 시 검증하지만 승인은 PG 타임아웃이 `app.refund.pg-timeout` 에 있어 검증하지 못했다. D-129 PR-C 에서 함께 고친다.

## References

- 계획: `docs/plans/D-129.md`
- 코드(결정 전): `ApprovalDispatchScheduler.java`(PR-B 에서 삭제) · 코드(결정 후): `payment-service/src/main/java/com/peekcart/payment/infrastructure/scheduler/ApprovalDispatcher.java` ·
  `ApprovalDispatchWorkers.java` · `V18__approval_dispatch_deadline_index.sql` ·
  `payment-service/src/main/java/com/peekcart/payment/application/PaymentApprovalService.java` (`claimNextReady` ·
  `closeNextExpiredWaiting` · `finalizeApproval`) · `payment-service/src/main/java/com/peekcart/payment/infrastructure/toss/TossClientConfig.java` ·
  `payment-service/src/main/java/com/peekcart/payment/application/RefundProperties.java` (`isLockLongerThanWorstCaseRun`) ·
  `payment-service/src/main/resources/db/migration/V11__payment_approval_ledger.sql` (인덱스)
- ADR-0007 (설정 소유) · ADR-0023 (승인 reconciliation) · ADR-0029 (테스트의 자율 writer) · ADR-0034 (비동기 승인과 예약 fence) ·
  D-024 (스케줄러 풀)

## Update Log

- 2026-12-15 (D-129 PR-C): "후속 결정에 미치는 영향" 에 적은 두 항목을 실행했다. 결정은 바뀌지 않았다.
  - 환불 dispatcher 를 같은 작업 큐로 옮겼다. 작업자 수는 `app.refund.dispatch-concurrency`(기본 2), claim 은 다음 `REQUESTED`
    1건을 `SKIP LOCKED` 로 잠근 뒤 기존 CAS 로 CLAIMED 를 쓴다(READ COMMITTED). 승인 · 환불 작업자는 `DispatchWorkers` 를 같이 쓴다.
  - PG 타임아웃 소유를 `app.refund.pg-timeout` 에서 `toss.payments.timeout` 으로 옮기고, `PgTimeBudget` 이 환불 claim lease 와
    환불 · 승인 reconciliation 의 ShedLock 잠금을 부팅 시 검증한다. 계산은 실행기의 호출 구성대로 센다. 예전 환불 검증식이 빠뜨린
    "이미 취소됨" 뒤 조회와 reconcile 의 선행 조회를 넣었다(기본값 reconcile 1건 최악 106초).
  - 승인 reconciliation 은 잠금 10분을 유지하고 1회 실행 예산을 `20 × 5` 에서 `20 × 1` 로 줄였다(최악 400초). ShedLock 은 Pod 가
    죽으면 잠금 시간까지 풀리지 않아, 잠금을 늘리면 그만큼 확정이 멈춘다.
- 2026-12-19 (D-129 P14): GKE 측정 결과. 결정은 바뀌지 않았다. 같은 클러스터에서 payment 이미지만 바꿔 지연 혼합 초당 20건 60초를
  3회씩 돌렸다. 작업 큐 전(before)은 READY backlog 최대 718~735, 승인 지연 중앙값 66초, 후(after)는 9~17, 1.2초다. 불변식(I1~I4)은
  모든 run 에서 지켜졌다. Pod 삭제를 겹친 after run 3회는 부하 판정 무효라 수치를 쓰지 않는다. 증적은
  `docs/progress/evidence/d129-payment-gke-2026-12-19.md` 다.
- 2026-12-19 (D-129 P14 재측정): 위 Pod 삭제 run 은 러너 결함으로 부하 전에 Pod 를 지웠다. 부하 중 크래시로 다시 돈 R1 · R4 × 3 은
  모두 불변식을 지켰고 PG 호출 전 중단 0건이다. after 는 크래시 중에도 READY backlog 최대 3~21, 승인 지연 중앙값 1.3~1.5초다.
