# PeekCart

> 모놀리식으로 시작해 도메인 서비스 5개로 나눈 이커머스 백엔드입니다.
> 재고 불일치, 이벤트 유실과 중복을 설계로 막고 GKE 에 배포해 부하를 걸어 확인했습니다.

[![CI](https://github.com/Kimgyuilli/PeekCart/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Kimgyuilli/PeekCart/actions/workflows/ci.yml)
![Java](https://img.shields.io/badge/Java-17-007396?style=flat-square&logo=openjdk&logoColor=white)
![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.5-6DB33F?style=flat-square&logo=springboot&logoColor=white)
![Spring Cloud](https://img.shields.io/badge/Spring%20Cloud-2025.0-6DB33F?style=flat-square&logo=spring&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL-8.0-4479A1?style=flat-square&logo=mysql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7.2-DC382D?style=flat-square&logo=redis&logoColor=white)
![Apache Kafka](https://img.shields.io/badge/Apache%20Kafka-3.8-231F20?style=flat-square&logo=apachekafka&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-GKE-326CE5?style=flat-square&logo=kubernetes&logoColor=white)

[결과 요약](#결과-요약), [아키텍처](#아키텍처), [모놀리식에서 MSA 로](#모놀리식에서-msa-로), [대표 사례](#대표-사례), [그 밖의 개선](#그-밖의-개선), [기술 스택](#기술-스택), [문서](#문서), [개발 환경](#개발-환경)

## 결과 요약

부하 수치는 GKE 에서 측정한 값입니다. 측정마다 조건이 달라서 시점과 조건을 같이 적었습니다.

| 항목 | 결과 | 조건 | 자세히 |
|---|---|---|---|
| 주문 생성 처리량 | 초당 54.0건에서 158.6건으로 (2.94배), p95 2.38초에서 879ms 로 | MySQL CPU 상한 500m 에서 2000m 으로 (2026-09-17) | [A](#a-mysql-cpu-상한이-병목이었다) |
| 재고 정합성 | 상품 하나에 초당 170건씩 주문이 들어와도 음수 재고 0, 품목별 재고 불일치 0 | product-service 레플리카 3개, 분산 락 없음 (2026-10-24, 10-26) | [B](#b-재고-경로에서-분산-락을-뺐다) |
| 이벤트 발행 | 재고 예약 결과 발행 대기(outbox 저장부터 발행 기록까지) p50 154초에서 0.5초로, 결제 전 만료 취소 3,839건에서 0건으로, 주문 생성 이벤트 발행 대기 p99 136\~146초에서 1초 안팎으로 | 초당 170건 경합 부하 (2026-10-24, 10-26, 12-08) | [C](#c-outbox-발행-설정이-처리량-상한이었다) |
| 사가 소비 | 주문 생성부터 재고 예약 확정까지 p99 146.8초에서 2.96초로(같은 상품 경합은 131\~138초에서 19.6초로), 소비 파티션 18개 모두 lag 누적 없음 | 초당 170건 60초 (2026-12-08, 12-19) | [E](#e-사가-소비가-주문-유입을-따라가지-못했다) |
| 결제 승인 | 승인 지연 p50 66초에서 1.2초로, 대기 승인 최대 718\~735건에서 9\~17건으로, Pod 삭제 중에도 중복 승인과 고아 과금 0 | 초당 20건, PG 지연 응답 2.5% (2026-12-19) | [F](#f-결제-승인을-한-건씩-보냈다) |
| 오토스케일링(HPA) | 부하 시작 42초 뒤 HPA 가 order-service 레플리카를 1개에서 3개로 늘리기로 결정, 93초에 3개 모두 Ready, 5xx 0 | 초당 100건 3분 (2026-10-24) | 아래 그래프 |
| 결제 연동 | Toss 테스트 API 로 승인과 환불 경로가 끝까지 성공 | Toss 공개 테스트 키 (2026-10-26) | [D](#d-이벤트-유실과-중복-실패를-다루는-메시징) |

<p align="center">
  <img src="loadtest/reports/2026-10-24/grafana/d078-hpa-e-hpa-pod-resources-p4.jpg" alt="order-service 가 레플리카 1개에서 3개로, gateway 가 2개에서 4개로 늘어나는 HPA 레플리카 그래프" width="760">
</p>
<p align="center"><sub>주문 부하 중 HPA 레플리카 수 (2026-10-24, GKE). order-service 는 레플리카 1개에서 3개로, gateway 는 2개에서 4개로 늘었습니다.</sub></p>

## 아키텍처

```mermaid
flowchart LR
    CL([클라이언트]) --> GW["Spring Cloud Gateway<br/>JWT 검증, 내부 토큰 서명, Rate Limit"]
    GW --> US["user-service<br/>회원, 인증"]
    GW --> PS["product-service<br/>상품, 재고 예약"]
    GW --> OS["order-service<br/>장바구니, 주문"]
    GW --> PY["payment-service<br/>결제, 환불"]
    GW --> NS["notification-service<br/>알림"]
    OS & PS & PY -->|Outbox 발행| KF[("Apache Kafka")]
    KF -->|멱등 소비| OS & PS & PY & NS
    PY -.-> TS["Toss Payments"]
    NS -.-> SL["Slack"]
    GW & US & PS --- RD[("Redis")]
    US & PS & OS & PY & NS --- DB[("MySQL<br/>서비스별 스키마")]
```

결제까지 성공한 주문 하나에서 서비스끼리 주고받는 메시지는 모두 Kafka 이벤트입니다.

```mermaid
sequenceDiagram
    actor U as 사용자
    participant O as order
    participant K as Kafka
    participant P as product
    participant Y as payment
    participant T as Toss

    U->>O: 주문 생성
    Note over O: 주문(PENDING)과 outbox 를<br/>한 트랜잭션에 저장
    O-->>K: order.created
    K-->>P: 재고 차감, 예약 RESERVED
    K-->>Y: 결제 원장 생성
    P-->>K: stock.reservation.result
    K-->>O: 예약 확정 기록
    K-->>Y: 결제 준비
    U->>Y: 결제 승인 요청 (202 Accepted)
    Y-->>K: payment.requested
    K-->>O: PAYMENT_REQUESTED
    K-->>P: 예약 fence APPROVAL_HELD
    P-->>K: stock.approval.result
    K-->>Y: 승인 실행 허가
    Y->>T: 결제 승인 (1회 호출)
    T-->>Y: 승인 완료
    Y-->>K: payment.completed
    K-->>O: PAYMENT_COMPLETED
    K-->>P: 예약 확정 CONFIRMED
```

결제가 실패하면 `payment.failed` 를 받은 product 가 예약을 풀어 재고를 되돌리고, order 는 주문을 취소합니다.
결제는 끝났는데 주문이 이미 취소됐거나 재고 예약이 없는 경우처럼 상태가 어긋나면, 보상 요청
(`order.compensation.requested`, `stock.compensation.requested`)을 받은 payment 가 환불하고 `payment.refunded` 로
보상을 마칩니다([ADR-0018](docs/adr/0018-compensation-refund-contract.md)).

그림에서는 notification 의 구독, `product.updated`(주문 서비스의 상품 단가 캐시), 승인 대사(reconciliation) 복구 토픽 4개, DLQ 토픽을
뺐습니다. 전체 토픽 표는 [상세 설계 §8-1](docs/04-design-deep-dive.md#8-1-이벤트-토픽-설계)에 있습니다.

## 모놀리식에서 MSA 로

| 항목 | 모놀리식 (Phase 1) | 현재 |
|---|---|---|
| 배포 단위 | Spring Boot 애플리케이션 하나 | 도메인 서비스 5개와 Spring Cloud Gateway |
| 데이터 | MySQL 하나 | MySQL 서비스별 스키마 5개 |
| 서비스 간 통신 | 같은 JVM 안의 `@TransactionalEventListener` | Kafka 와 Transactional Outbox, Choreography Saga |
| 결제 실패 처리 | 커밋 뒤 이벤트를 받아 실행하는 로컬 보상 트랜잭션 | 각 서비스가 이벤트를 받아 주문 취소와 재고 복구를 처리 |
| 실행 환경 | Docker Compose, 애플리케이션은 로컬 실행 | Kubernetes(Kustomize), 부하 측정은 GKE |

Phase 1 모놀리식 구현, Phase 2 성능 개선(Redis 캐시, Kafka 와 Outbox, 재고 동시성 제어), Phase 3 인프라와 테스트
(K8s 배포, Prometheus 와 Grafana, 부하 테스트, HPA), Phase 4 MSA 분리 순서로 진행했습니다. Phase 5 부터는 로드맵 없이
필요한 작업을 골라서 합니다. 단계별 이력은 `docs/progress/PHASE1.md`\~`PHASE6.md` 에 있습니다.
서비스를 분리한 순서와 공유 MySQL 을 서비스별 스키마로 나눈 과정은 블로그에 썼습니다([학습 기록 20](https://blog.rlarbdlf222.workers.dev/blog/peekcart-monolith-peel-order/),
[학습 기록 21](https://blog.rlarbdlf222.workers.dev/blog/peekcart-db-per-service-schema/)).

## 대표 사례

### A. MySQL CPU 상한이 병목이었다

- **문제**: VU 200, 목표 300 rps, 2분 부하에서 주문 생성이 초당 54.0건에 그쳤습니다. 측정 중 MySQL CPU 는
  498m/500m 로 상한까지 사용하고 있었습니다.
- **결정**: 다른 조건은 그대로 두고 MySQL `limits.cpu` 만 바꿨습니다. 상품 상세 조회를 500m, 2000m, 다시 500m 순서로
  측정해 상한을 되돌리면 처리량도 돌아오는지 확인했습니다. 처리량이 돌아오는 것을 본 뒤 base 상한을 2000m 으로 정했습니다([ADR-0027](docs/adr/0027-mysql-cpu-limit-baseline.md)).
- **결과**: 주문 생성은 초당 54.0건에서 158.6건으로 2.94배가 됐고, p95 는 2.38초에서 879ms 로 낮아졌습니다. 상품 상세(캐시 OFF)는
  393 rps 에서 904 rps 로 올랐고, MySQL CPU throttling 시간은 60초 런 기준 147.6초에서 0.1초로 줄었습니다. 500m 으로 되돌리자 392.6 rps 로 돌아왔습니다(처음 500m 측정과 0.2% 차이).
- 근거: [주문 경로 측정](docs/progress/evidence/d002bc-gke-20260917.md), [읽기 경로 측정](docs/progress/evidence/d026-d002a-read-ceiling-20260920.md)
- 블로그 글: [학습 기록 28: "병목이 아니다"라는 측정은 무엇을 배제했을까?](https://blog.rlarbdlf222.workers.dev/blog/peekcart-ruled-out-bottleneck/)

### B. 재고 경로에서 분산 락을 뺐다

- **문제**: Phase 4 경합 실험(product-service 레플리카 3개, 같은 상품)에서 락 획득 실패(`PRD-004`)는 0건인데 낙관적 락 충돌 7건이 DLQ 로
  갔습니다. 락 획득은 늘 성공했지만 커밋에서 충돌했고, 오버셀은 `@Version` 이 막고 있었습니다. 코드를 다시 보니 락
  구간 안에는 쓰기가 없었고, 락은 재고를 바꾸는 경로 3개 중 1개에만 적용돼 있었으며, Redis 장애 때는 락 없이 그대로 진행했습니다(fail-open).
- **결정**: 재고 경로의 Redis 분산 락을 빼고 `@Version` 낙관적 락으로 통일했습니다. 고정 간격으로 재시도하면 함께 충돌한
  Consumer 가 같은 시각에 다시 시도해 또 충돌하므로 재시도 간격에 jitter 를 넣었습니다([ADR-0025](docs/adr/0025-inventory-concurrency-control.md)).
- **결과**: product-service 레플리카 3개 환경에서 상품 하나에 초당 170건씩 주문이 들어와도 음수 재고 0, 품목별 재고 불일치 0 이었습니다(유효 측정 3회).
- **이어서**: 발행 대기가 줄어든 뒤(사례 C) 같은 부하에서 재시도 대기가 같은 상품 주문의 소비를 막는 주 병목이 됐습니다. 재고 차감과
  반환을 조건부 원자 UPDATE 로 바꿔 충돌과 재시도를 없앴습니다([ADR-0051](docs/adr/0051-inventory-conditional-update.md)). 2026-12-19 GKE 비교에서 MySQL CPU 스로틀 0,
  DB 노드 CPU 사용 상한의 38% 로 되돌림 조건에 들지 않아 유지했습니다([ADR-0053](docs/adr/0053-inventory-conditional-update-revert-judgment.md)).
- 근거: [2026-10-24 측정](docs/progress/evidence/d078-gke-20261024.md), [2026-10-26 측정](docs/plans/done/D-108.md)
- 블로그 글: 사례 A 와 같은 글의 [재고 분산 락 절](https://blog.rlarbdlf222.workers.dev/blog/peekcart-ruled-out-bottleneck/#재고-분산-락-원인을-구별하지-못한-0건)

### C. Outbox 발행 설정이 처리량 상한이었다

- **문제**: outbox poller 기본값(5초마다 100건)의 이론 상한은 초당 20건입니다. Phase 4 에서 주기 500ms, 배치 500건으로
  바꾸면 초당 77.3건(4.8배)까지 오르는 것을 확인했지만 기본값은 그대로였습니다. 2026-10-24 경합 측정에서 product-service 의
  발행률이 상한인 초당 20건에서 더 오르지 않았고, 예약 결과가 늦게 나가 주문 10,111건 중 3,839건이 결제 전에 만료 취소됐습니다.
- **결정**: base 기본값을 주기 500ms, 배치 500건으로 바꿨습니다([ADR-0045](docs/adr/0045-outbox-polling-throughput-defaults.md)).
- **결과**: 2026-10-26 같은 부하(초당 170건, 60초)에서 재고 예약 결과의 발행 대기 p50 이 154초에서 0.5초로 줄었고, 만료
  취소는 0건이 됐습니다(DLQ 로 간 주문 제외). 주문 유입 속도(초당 170건)는 같고, VU 는 10-24 가 200, 10-26 이 450 이었습니다.
- **이어서**: 기본값을 바꾼 뒤에도 order-service 는 이벤트마다 트랜잭션을 열어 발행을 기록했고, 부하 중 발행 속도가 주문 유입
  속도보다 느렸습니다(2026-10-26 주문 생성 이벤트 발행 대기 p99 136\~146초). broker ack 를 받은 이벤트를 사이클 끝에 UPDATE 문 하나로 한꺼번에
  기록하도록 바꿨습니다([ADR-0049](docs/adr/0049-outbox-cycle-batched-publish-record.md)). 2026-12-08 같은 부하(초당 170건, 60초)에서
  주문 생성 이벤트 발행 대기 p99 는 136\~146초에서 0.93\~1.10초로 줄었고, 부하 중 발행 수를 주문 수로 나눈 값은 0.99 였습니다.
  주문 생성부터 재고 예약 확정까지 걸린 시간 p99 도 240.7\~241.9초에서 131.1\~138.1초로 줄었습니다. ADR-0049 부터 발행 시각을 사이클 끝에 기록하므로 10-26 값과는 기준이 조금 다릅니다.
- 근거: [2026-09-17 측정](docs/progress/evidence/d002bc-gke-20260917.md), [2026-10-24 측정](docs/progress/evidence/d078-gke-20261024.md), 지연 집계([10-24](loadtest/reports/2026-10-24/latency-summary.txt), [10-26](loadtest/reports/2026-10-26/latency-summary.txt), [12-08](loadtest/reports/2026-12-08/latency-summary.txt))

<p align="center">
  <img src="loadtest/reports/2026-10-24/grafana/d078-5-drain-contend-r3-saga-p2.jpg" alt="product-service 발행률이 초당 20건 근처에서 더 오르지 않는 Outbox 발행률 그래프" width="760">
</p>
<p align="center"><sub>기본값을 바꾸기 전 경합 측정(2026-10-24, 초당 170건 주문 60초)의 Outbox 발행률. product-service 발행률(파란 선)이 초당 20건 근처에서 더 오르지 않습니다.</sub></p>

### D. 이벤트 유실과 중복, 실패를 다루는 메시징

Outbox, 멱등성 처리, DLQ 원장은 공유 모듈 `peekcart-common-messaging` 하나에 있고, order, product, payment,
notification 이 함께 사용합니다([ADR-0033](docs/adr/0033-shared-messaging-module.md)).

- **유실**: 비즈니스 데이터와 이벤트를 같은 DB 트랜잭션으로 outbox 테이블에 저장하고, poller 가 Kafka 로 발행합니다.
- **중복**: Consumer 는 `processed_events` 로 이미 처리한 이벤트를 걸러냅니다.
- **실패**: 재시도 뒤에도 실패한 메시지는 DLQ 토픽을 거쳐 서비스별 DLQ 원장에 남고, 알림을 받은 관리자가 원장 상태를
  바꾸거나 replay 합니다([ADR-0020](docs/adr/0020-dlq-replay-contract.md)).
- **결제**: 승인 전에 재고 예약을 fence 상태(`APPROVAL_HELD`)로 바꿉니다. 이 상태의 예약은 주문 취소나 만료로 해제되지 않습니다([ADR-0034](docs/adr/0034-approval-reservation-fence.md)).
  승인 원장과 주문 단위 멱등키를 써서 같은 요청이 다시 와도 같은 결론이 나오게 합니다. PG 승인 호출 중 crash 나 timeout 으로
  결과를 알 수 없으면 PG 결제 조회로 승인 여부를 확인해 원장 상태를 확정합니다([ADR-0023](docs/adr/0023-payment-approval-reconciliation.md)). Toss 테스트 API 를 실제로 호출해 승인과 환불 경로가
  끝까지 성공하는 것을 확인했고 실제 응답 8건을 테스트 fixture 로 고정했습니다(`TossSandboxResponseTest` 13건).
- 근거: [Toss 실호출 기록](docs/progress/evidence/d064-toss-sandbox-20261026.md), [ADR-0012](docs/adr/0012-phase4-db-event-saga-contract.md), [ADR-0018](docs/adr/0018-compensation-refund-contract.md)
- 블로그 글: [학습 기록 11: 같은 이벤트가 두 번 왔다(Consumer 멱등성과 DLQ)](https://blog.rlarbdlf222.workers.dev/blog/peekcart-consumer-idempotency-dlq/),
  [학습 기록 26: DLQ 메시지를 원래 토픽에 다시 넣기 전에 무엇을 정해야 할까](https://blog.rlarbdlf222.workers.dev/blog/peekcart-dlq-replay-four-questions/),
  [학습 기록 24: 롤백되지 않는 환불 호출에서 '한 번'은 어디서 셀까](https://blog.rlarbdlf222.workers.dev/blog/peekcart-saga-refund-exactly-once/)

### E. 사가 소비가 주문 유입을 따라가지 못했다

- **문제**: 발행 대기가 1초 안팎으로 줄어든 뒤(사례 C)에도 초당 170건 60초 부하에서 재고 예약 group 의 lag 이 파티션당 2,600\~3,200건
  쌓였고, 주문 생성부터 재고 예약 확정까지 p99 가 131\~147초였습니다. 사가 리스너는 서비스마다 스레드 하나였습니다.
- **결정**: 하네스가 리스너 처리 시간과 파티션별 lag 을 run 마다 남기게 해 막는 group 과 레코드당 비용을 먼저 갈랐습니다. 그 결과로
  레코드당 비용을 줄였고(재고 조건부 UPDATE, 커넥션 풀 autocommit 끄기, 멱등 기록 한 문장), `order.created` 를 3파티션에서
  6파티션으로 늘려 리스너 동시성을 파티션 수에 맞췄습니다([ADR-0052](docs/adr/0052-order-created-partitions-and-consumer-concurrency.md)).
  측정 환경의 MySQL 은 전용 노드로 옮겼습니다([ADR-0054](docs/adr/0054-measurement-mysql-node-and-order-replicas.md)).
- **결과**: 2026-12-19 같은 부하에서 consumer group 4개의 파티션 18개 모두 lag 이 쌓이지 않았습니다. 주문 생성부터 재고 예약 확정까지
  p99 는 분산 주문에서 146.8초에서 2.96초로, 같은 상품 경합에서 131.1\~138.1초에서 19.6초로 줄었습니다. order-service 커넥션 풀 대기 0,
  음수 재고 0 이었습니다.
- 근거: [판정 출력](loadtest/reports/2026-12-19b/d128-judge-s1.txt), 지연 집계([12-08](loadtest/reports/2026-12-08/latency-summary.txt), [12-19](loadtest/reports/2026-12-19b/latency-summary.txt)), [시각 기록](loadtest/reports/2026-12-19b/session-timeline.md)

### F. 결제 승인을 한 건씩 보냈다

- **문제**: 승인 dispatcher 는 ShedLock 실행 하나 안에서 승인을 한 건씩 PG 에 보냈습니다. 느린 PG 응답 하나가 뒤의 승인을 모두
  막았고, payment Pod 를 늘려도 한 Pod 에서만 돌았습니다. 초당 20건 부하에 PG 지연 응답을 2.5% 섞자 대기 승인이 700건 넘게 쌓였습니다.
- **결정**: ShedLock 을 빼고, 작업자 4개가 `FOR UPDATE SKIP LOCKED` 로 다음 승인 한 건씩 잠가 처리하는 작업 큐로 바꿨습니다. 원장당
  PG 승인 호출 1회와 결과 불명 시 조회로 확정하는 규칙은 그대로입니다([ADR-0050](docs/adr/0050-approval-dispatch-concurrency.md)).
- **결과**: 같은 부하에서 대기 승인 최대가 718\~735건에서 9\~17건으로, 승인 지연 p50 이 66초에서 1.2초로 줄었습니다(각 3회). p99 는 PG
  시간 예산과 대사 주기가 정해 두 버전이 비슷합니다(228\~279초). 부하 중 payment Pod 를 지운 run 4회에서도 주문당 PG 승인 호출 1회
  이하, 고아 과금 0, 상태 일치, 미확정 0 을 모두 지켰습니다.
- 근거: [GKE 측정 기록](docs/progress/evidence/d129-payment-gke-2026-12-19.md)

## 그 밖의 개선

| 항목 | 결과 | 조건 | 근거 |
|---|---|---|---|
| CI 시간 | 36분에서 11\~15분으로 | PR 한 건의 워크플로 전체 소요 시간 (2026-09-22, 2026-10-24\~27) | 워크플로 재배치와 통합 테스트 컨테이너 공유([ADR-0028](docs/adr/0028-integration-test-container-lifecycle.md)), e2e 를 러너 3개로 나눠 병렬 실행([ADR-0044](docs/adr/0044-ci-critical-path-and-docs-only-skip.md)), [블로그 글](https://blog.rlarbdlf222.workers.dev/blog/peekcart-ci-critical-path/) |
| 조회 캐시 | 캐시를 켠 상품 상세 4,052 rps(p95 135ms, 503 0.14%), 목록 3,477 rps(p95 181ms, 503 0) | GKE, product-service 레플리카 1개, k6 VU 400, DB 조회 bulkhead 1 (2026-12-08) | [시각 기록](loadtest/reports/2026-12-08/session-timeline.md), 이전 측정(모놀리식, 2.31배) [리포트](loadtest/reports/2026-04-09/REPORT.md)와 [블로그 글](https://blog.rlarbdlf222.workers.dev/blog/peekcart-cache-effect-measurement/) |
| 커서 페이지네이션 | 페이지 깊이 900 에서 검사 행 수 cursor 20, offset 920 (46배) | Testcontainers MySQL 8.0.46 (2026-08-30) | [실행 계획 기록](docs/progress/evidence/impl6-cursor-queryplan-20260830.md), [블로그 글](https://blog.rlarbdlf222.workers.dev/blog/peekcart-unsorted-pagination-cursor/) |

## 기술 스택

| 분류 | 기술 |
|---|---|
| 언어와 프레임워크 | Java 17, Spring Boot 3.5, Spring Cloud Gateway(Spring Cloud 2025.0), Spring Data JPA |
| 데이터 | MySQL 8.0 (서비스별 스키마), Flyway, Redis 7.2 |
| 메시징 | Apache Kafka 3.8, Transactional Outbox, ShedLock |
| 외부 연동 | Toss Payments, Slack Webhook |
| 인프라 | Docker, Kubernetes(Kustomize), GKE, minikube |
| 모니터링 | Prometheus, Grafana |
| 테스트와 측정 | JUnit 5, Mockito, Testcontainers, k6, GitHub Actions |
| 구조 | Gradle 멀티모듈 모노레포, 4-Layered + DDD |

## 문서

문서 전체의 위치와 역할은 [문서 맵](docs/README.md)에 있습니다.

| 설계 문서 (현재 상태) | 내용 |
|---|---|
| [프로젝트 개요와 기술 스택](docs/01-project-overview.md) | 목표, 기술 선택과 대안 비교, 운영 환경 |
| [아키텍처](docs/02-architecture.md) | 4-Layered + DDD, 시스템 다이어그램, 모듈과 배포 구조 |
| [요구사항](docs/03-requirements.md) | 기능과 비기능 요구사항, 핵심 API |
| [상세 설계와 결정](docs/04-design-deep-dive.md) | Kafka 이벤트 설계, 재고 동시성과 Saga 같은 주요 결정, 한계와 트레이드오프 |
| [데이터 설계](docs/05-data-design.md) | 서비스별 ERD, 공통 메시징 테이블, 인덱스 전략 |
| [테스트 전략](docs/06-testing-strategy.md) | 레이어별 테스트, E2E 계약 게이트, 성능 테스트 시나리오 |

| 찾는 것 | 위치 |
|---|---|
| 결정 근거 | [ADR 색인](docs/adr/README.md) |
| 열린 작업과 부채 | [docs/TASKS.md](docs/TASKS.md) |
| 단계별 작업 이력 | `docs/progress/PHASE1.md`\~`PHASE6.md` |
| 운영 절차 | `docs/runbooks/` |
| 부하 측정 절차 | [loadtest/README.md](loadtest/README.md) |

## 개발 환경

클론한 뒤 한 번 설정합니다.

```bash
git config core.hooksPath .githooks
```

커밋할 때 `pre-commit` 훅은 커밋 분류를, `commit-msg` 훅은 메시지 문체를 검사합니다. 설정하지 않으면 훅이 실행되지 않고 경고도 나오지 않습니다.

| 훅 | 검사 | 우회 변수 |
|---|---|---|
| `pre-commit` | "한 커밋 = 한 분류" ([`/ship`](.claude/commands/ship.md) §3) | `HPX_ALLOW_MIXED=1 git commit ...` |
| `commit-msg` | 메시지 문체 (`docs/conventions/writing.md`) | `HPX_ALLOW_STYLE=1 git commit ...` |

분류 검사와 문체 검사를 따로 끌 수 있게 우회 변수를 나눴습니다. 변수가 하나면 혼합 커밋을 의도할 때 문체 검사까지
함께 꺼집니다.
