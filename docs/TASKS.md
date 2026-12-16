# PeekCart — Task 관리

> 현행 작업을 **PR 단위**로 추적한다. PR 1개 = 부채/기능 1묶음.
> 상태: `🔲 대기` / `🔄 진행 중` / `◐ 부분 완료` / `✅ 완료` / `⏸ 보류`

## 문서 맵

| 대상 | 경로 |
|---|---|
| 전체 문서 맵 (레이어·폴더·하네스 앵커·증적 위치) | `docs/README.md` |
| Phase 1~3 task 이력 (아카이브) | `docs/progress/TASKS-archive-phase1-3.md` |
| Phase 4 task 이력 (아카이브) | `docs/progress/TASKS-archive-phase4.md` |
| 완료된 D- 행 | `docs/progress/TASKS-done.md` |
| Phase 4 설계·실행 로드맵 (ADR 시퀀싱·구현 순서) | `docs/progress/archive/phase4-design-roadmap.md` |
| 진입 전 부채 해소 로드맵 (버킷 1 완결, 버킷 2/3 이관·게이트) | `docs/progress/archive/phase4-prep-debt-roadmap.md` |
| 부채 후보 분류·승격 매핑 (L-001~L-022) | `docs/progress/archive/phase4-prep-debt-roadmap.md §2~5` |
| Phase별 작업 이력 | `docs/progress/PHASE1.md` · `PHASE2.md` · `PHASE3.md` · `PHASE4.md` · `PHASE5.md` · `PHASE6.md` |

---

## 현재 단계: Phase 6 — 수요 기반 (로드맵 없음, 2026-10-27~, see ADR-0047)

> **Phase 1~4 로 사전 로드맵은 끝났다.** Phase 5 에 이어 Phase 6 도 순서표가 없다. 필요하다고 느낀
> 시점에 항목을 추가하고 그때 착수한다.
>
> **추적 축은 아래 §개발 부채 / 작업 표 하나다.** 기존 D- 번호를 그대로 이어 쓴다
> (다음 번호 = 이 표와 `docs/progress/TASKS-done.md` 의 최대 번호 + 1). "부채 해소"와 "새로 하고 싶은 것"을 표에서 구분하지 않는 것은
> 의도다 — 수요 기반에서는 둘 다 *지금 필요하다고 판단한 작업* 이라는 같은 성격이고,
> 표를 나누면 어느 쪽에 적을지부터 정해야 해서 추가 비용이 생긴다.
>
> **항목 추가 규칙**: `영역` · `요약`(왜 필요한지가 요약에 들어간다) · `묶음`(발견 맥락 —
> 세션/PR/문서) · `상태`. 로드맵이 없으므로 **동기를 요약에 적어 두지 않으면 나중에
> 왜 적었는지 복원할 수 없다.** 착수 시 `/plan`, 머지 시 `/done`.
>
> **단계 종결 조건 없음.** 순서표 소진이 아니라 사용자 결정으로 닫고, 열린 행은 그대로 다음 단계로 넘긴다(see ADR-0047). 열린 표가 곧 현황이다.
>
> 열린 항목은 아래 표에 있다. 완료된 행은 `docs/progress/TASKS-done.md` 로 옮긴다.

지난 단계: Phase 5(2026-09-22~2026-10-27)는 이력 `docs/progress/PHASE5.md` 와 완료 행 `docs/progress/TASKS-done.md` ·
Phase 4 는 `docs/progress/TASKS-archive-phase4.md` ·
Phase 1~3 은 `docs/progress/TASKS-archive-phase1-3.md`.

---

## 개발 부채 / 작업 (Tech Debt & Backlog)

> 여기서는 **열린 행**만 추적한다. 완료된 행은 `docs/progress/TASKS-done.md`(D-001~D-012 상세는 `TASKS-archive-phase1-3.md §개발 부채`)에 있다.

### Live / 신규

| ID | 영역 | 요약 | 묶음 | 상태 |
|---|---|---|---|---|
| D-065 | DLQ / Replay | **DLQ replay 가 개방된 적이 없고 개방 전제 검증 다섯 가지가 남아 있다** — kill-switch `APP_DEAD_LETTER_REPLAY_ENABLED` 는 4개 ConfigMap 모두 `"false"` 이며 계획 §9 4단계(닫힌 채 배포 → P22 증적 → 게이트웨이 관리자 라우트 → 개방 → 리허설)는 미실행. 미검증·미수행: ① 게이트웨이 경유 진입점 실제 스택 관통(ADMIN 토큰 → `/api/v1/admin/deadletter/*` → `ROLE_ADMIN`, ROLE_USER 403 — V-40, 라우트 계약과 엔드포인트 가드를 각각만 관측) ② `scripts/replay-drain-preflight.sh` 의 수집 계층(`kubectl exec` 기반 DB·Kafka 조회, 판정 계층만 fixture 관통) ③ `record_kind`·`root_record_id` `NOT NULL` contract 마이그레이션(계획 §10 R1, 그때까지 N16 은 코드 경로로만 강제) ④ 원장 `original_timestamp` NULL 비율(P22, 운영 표본 0 → 미측정, 처분은 ADR-0022 §D6 분기표) ⑤ GKE 실적용(계획 §10 R2 — `ALTER_CONFIGS` 권한·실제 좌표 읽기). 개방 세션에서 함께 처리될 묶음 | 블로그 25편 작성 중 재확인(2026-10-12) · 출처 PHASE4 ④-c-2b-4a 미충족 2·4 · ④-c-2b-4b 미충족 · 계획 §9·§10 R1/R2 | ⏸ 보류(2026-10-25 사용자 결정: 운영 환경이 엮인 ④ 운영 표본과 ③ 의 운영 writer 정지·전환 증빙·운영 DDL 적용을 범위에서 뺀다). ③ 코드 몫 [#244](https://github.com/Kimgyuilli/PeekCart/pull/244): 4서비스 record_kind·root_record_id NOT NULL contract(DEFAULT 없음)와 DDL 전 가드, 위반 행은 history 없이 거부하고 자동 보정하지 않음, main `a1f831a` CI40132854886 성공. ②⑤ 는 D-078 재측정 세션 S4(2026-10-25, [#246](https://github.com/Kimgyuilli/PeekCart/pull/246))에서 실제 스택으로 재확인해 끝났다: ② `replay-drain-preflight.sh` 단독 실행과 배포 래퍼 경로 모두 exit 0, ⑤ 토픽 상태 가드가 토픽 30개(payment 6개 포함)의 파티션·계약 7키와 업무 group 27개 할당 일치. 남은 것은 ③ 운영 몫과 ④ 운영 표본이다. 이전 진행: writer #201·권한 예외 #211·signed gateway [#210](https://github.com/Kimgyuilli/PeekCart/pull/210)·수집 판정 [#189](https://github.com/Kimgyuilli/PeekCart/pull/189) 무료 범위 부분 병합. 최신 #189 main7915f26 CI39619377710 성공/6publish 성공(한 payment image job API 상태 지연, 내부 Complete job 성공). 실제 MySQL/Kafka adapter [#212](https://github.com/Kimgyuilli/PeekCart/pull/212) 무료 범위 병합(main e45d321 CI39636215009/6publish 성공); 제약 #202·Flyway #207 최신 병합 검증, 운영 표본/GKE/NOT NULL 실제적용 미완. replay 비개방 유지. GKE 확인(D-078 세션 2026-10-24, [#230](https://github.com/Kimgyuilli/PeekCart/pull/230)): ② 실제 스택 실행 **실패**(`replay-drain-preflight.sh` Kafka `localhost:9092` 고정, k8s 29092라 DLQ group lag 조회 전부 실패·exit 1) · ⑤ effective 토픽 30개 중 24개 선언값 일치, payment 토픽 6개 브로커 기본값. 두 결함은 D-106 ⑨⑩ 으로 추적. ① 은 [#210](https://github.com/Kimgyuilli/PeekCart/pull/210) 에서 로컬 signed stack 으로 실제 HTTP 관통을 확인해 끝났다(`docs/plans/done/D-065-signed-gateway.md` 완료 기록, 2026-10-24 정정). 남음: ③ NOT NULL contract 적용 · ④ 운영 표본(운영 환경 부재로 차단) · ②⑤ 수정 후 재확인(과금 세션, ⑤ 의 원인은 D-106 ⑩ [#237](https://github.com/Kimgyuilli/PeekCart/pull/237) 로 보완했고, 재확인은 파티션 수와 group 할당까지 보는 측정 전 토픽 상태 가드 [#239](https://github.com/Kimgyuilli/PeekCart/pull/239) 로 한다) |
| D-084 | Payment / Operations | **보호 승인 장기 미결의 증빙 기반 복구 경로가 없다** — PG 호출 전 중단 후 영구 404는 UNRESOLVED/APPROVAL_HELD를 유지한다. 기존 코드가 수동 FAILED로 닫은 보호 원장도 자동 복구하지 않는다. ADR-0035의 read-only 진단 후 PG·예약·환불 대사를 수행하고, 권한·증빙·감사 및 재고 1회 복구를 검증하는 운영 복구 절차/진입점이 필요하다. 시간 경과나 단순 운영자 확인만으로 해제하지 않는다 | D-060 후속 보강 [#176](https://github.com/Kimgyuilli/PeekCart/pull/176) · ADR-0035 Limits/Rollout diagnostics | ⏸ 보류(2026-10-25 사용자 결정: PG·운영이 엮인 항목은 이번 범위에서 뺀다. 재개 조건: 영구 404 의 PG 발급 무과금 증빙 원천·형식 확보). 이전 진행: 부분 병합 [#181](https://github.com/Kimgyuilli/PeekCart/pull/181) — 서버 직접 PG 확정 결과 복구 구현. 영구 404의 신뢰 가능한 PG 발급 증빙 원천·형식 미확보로 전체 미완 |
| D-125 | Gateway / Cache | **Redis 장애 때 외부 상품 조회가 gateway 에서 503 이 되어 Pod 사본 응답(ADR-0046 D4)이 사용자에게 닿지 않는다** — gateway `product-catalog` 라우트(`/api/v1/products/**`)에 `FailClosedRedisRateLimiter` 가 걸려 있고, product 캐시와 같은 `redis` 를 쓴다. Redis 오류는 `RateLimiterUnavailableException` 으로 올라가 `GatewayAuthenticationFilter.proceed` 가 503(`RATE_LIMITER_UNAVAILABLE`)으로 끝내므로 요청이 product 까지 가지 않는다. ADR-0013 D3 은 공개 상품 조회의 rate limit 을 Redis 장애 시 fail-closed 로 정하고 가용성 영향을 트레이드오프로 받아들였다. 그 뒤 ADR-0046 D4 가 product 에 장애 중 마지막 값 응답을 더했지만 이 상호작용은 다루지 않았다(`docs/runbooks/redis-cache-fallback.md:44` 는 두 정책의 대비만 적는다). 처분 미정. 후보: ① 조회 라우트만 fail-open 이나 로컬 한도로 대체(ADR-0013 D3 재결정) ② rate limit 용 Redis 분리(새 인프라) ③ 현행 유지, ADR-0046 에 외부 경로에서는 효과가 없다고 명시. ①② 는 ADR 선행 | D-124 계획 코드 검증(2026-12-07) · ADR-0013 D3 · ADR-0046 D4 · 관련: D-109 | 🔲 대기 |
| D-126 | Product / Cache | **Redis 장애 중 product 조회 처리량이 정상의 5~11% 로 떨어진다** — D-124 R3(Redis 0 replica, product 직접 경로, 400 VU)에서 200 rps 가 detail 192.2(정상 4,052.5)·list 387.5(정상 3,477.3), p95 2,334·1,261ms 였다. 503 은 0 이고 DB 조회는 키 수에 묶였으므로 ADR-0046 D4 의 판정 기준은 통과했지만, 처리량과 지연은 ADR-0046 이 다루지 않았다. 원인은 요청마다 Redis 연결 시도(`spring.data.redis.connect-timeout: 300ms`) 뒤 Pod 사본으로 넘어가는 비용으로 추정하며 확인하지 않았다. 처분 미정(원인 확인 뒤 장애 감지 시 Redis 시도 건너뛰기 등 후보, ADR 선행 여부는 그때 판단). D-125 가 처리되지 않으면 외부 경로에서는 gateway 503 이 먼저라 사용자에게는 이 현상이 보이지 않는다 | D-124 세션(2026-12-08) R3 계획 밖 관찰 · `loadtest/reports/2026-12-08/session-timeline.md` · ADR-0046 D4 · 관련: D-125 | 🔲 대기 |
| D-127 | Kafka / Capacity | **D-122 kafka-pvc 용량 산정의 유입 항목이 실측과 3.3배 다르다** — D-124 W run 당 Kafka 데이터 증가는 15~16MiB 였고, D-122 유입 산식(주문당 레코드 5개 × 1KiB, A2·A3)으로 10,201건이면 약 50MiB 다. D-124 계획 §3.2 규칙(2배 이상 차이면 재산정 미해결)에 따라 등록한다. 측정 overlay 는 5개 중 `order.created`·`stock.reservation.result` 2개만 만들어 만든 레코드 수 기준이면 약 20MiB(1.3배 안)다. 결제까지 도는 경로의 레코드 수·크기로 산정 표의 유입 항목을 다시 맞출지 정한다. 10Gi 상한 자체는 이번 세션에서 여유가 컸다(run 7개 뒤 사용 102MiB) | D-124 세션(2026-12-08) §3.2 Kafka 증가량 · `docs/plans/done/D-122.md` 산정 표 | 🔲 대기 |
| D-128 | Order / Product / Kafka | **주문 생성 이벤트(`order.created`) 소비 속도가 유입의 3분의 1 이하라 사가 왕복 p99 가 2분을 넘는다** — D-124 W(초당 170건 60초, product replicas 3)에서 outbox 발행 대기 p99 는 order 0.93~1.10초 · product 0.57~0.67초인데, 사가 왕복 p50 / p99 는 55.4~90.3초 / 131.1~146.8초였다. k6 종료 뒤 전 group lag 0 까지 134~184초라 부하 60초를 더하면 주문 10,201건 소비에 194~244초, 초당 약 42~53건이다. 충돌 3회 · DLQ 0 인 spread run(s1)이 가장 느렸으므로(184초) 재고 경합이 주원인은 아니다. `order.created` 는 파티션 3개이고 리스너 동시성 설정이 없어(기본 1) group 마다 동시에 처리하는 레코드는 최대 3건이다. 그 처리 속도라면 레코드당 약 57~71ms 로 추정한다. Grafana lag 패널(`records_lag_max`)에서 밀린 group 은 product `StockReservationConsumer`(약 2,800~3,200)와 payment `PaymentEventConsumer`(약 1,700~2,000)다. 다만 부하 중 수집 공백과 끝부분이 갱신되지 않은 값이 있어 어느 쪽이 사가 경로를 막았는지는 확인하지 않았다. 하네스가 리스너 처리 시간과 파티션별 lag 을 남기지 않아 레코드당 시간의 내역도 모른다. 처분 미정: 먼저 리스너 처리 시간과 파티션별 lag 을 하네스에 더해 측정하고, 그 결과로 레코드당 비용 축소와 파티션 · 동시성 증설 중 고른다. 파티션 증설은 키 순서와 기존 토픽에 영향이 있어 ADR 선행 | D-124 세션(2026-12-08) 실행 기록 "남은 사가 지연은 발행이 아니라 소비 쪽이다" · `loadtest/reports/2026-12-08/latency-summary.txt` · `loadtest/reports/2026-12-08/grafana/d078-5-s3-c0-*-kafka-lag-p1.json` · 관련: ADR-0049 | 🔄 진행 중(PR-A 계측 · 로컬 실측 [#284](https://github.com/Kimgyuilli/PeekCart/pull/284), P4 판정 규칙 고정 · 수집 보강 [#285](https://github.com/Kimgyuilli/PeekCart/pull/285), P4 세션 중 역할별 배치 · lag 표본 [#288](https://github.com/Kimgyuilli/PeekCart/pull/288), P4 GKE 실측 2026-12-15(측정 6회 유효, 계획 §4.9) · 기록 [#289](https://github.com/Kimgyuilli/PeekCart/pull/289). P5 선택 2026-12-16(계획 §5, ADR-0051 · ADR-0052) [#290](https://github.com/Kimgyuilli/PeekCart/pull/290). PR-B2 재고 조건부 UPDATE(계획 §5.5) [#291](https://github.com/Kimgyuilli/PeekCart/pull/291). PR-B3 order 풀 autocommit 끄기와 트랜잭션 밖 쓰기 가드(계획 §5.6, "트랜잭션 밖 운영 쓰기" 전제는 틀려 ADR-0052 Update Log 로 정정) [#292](https://github.com/Kimgyuilli/PeekCart/pull/292). PR-C D-132 order 동기 경로 문장 감축 · 동기 수요 항 [#293](https://github.com/Kimgyuilli/PeekCart/pull/293). PR-B4 `order.created` 6파티션 · 사가 소비 동시성 · 서비스 풀 예산 · MySQL `max_connections` 300(계획 §5.7, 151 대조 실패로 사용자 결정, ADR-0052 Update Log) [#294](https://github.com/Kimgyuilli/PeekCart/pull/294). 다음: PR-D P6 준비(D-129 §P14 before 커밋을 docs 를 뺀 코드만 되돌림으로 재정의 포함)) |
| D-129 | Payment / Approval / Measurement | **결제 승인 dispatcher 가 PG 호출을 한 건씩 순차로 해서 느린 호출 하나가 뒤의 승인 전체를 막고, 결제 경로는 부하 · 장애 주입 아래에서 잰 적이 없다** — `ApprovalDispatchScheduler` 는 ShedLock 실행 안에서 for 루프로 후보마다 claim → PG → 확정을 한다(PG 타임아웃 10초). 계산상 순차 상한은 초당 25~33건이고, 클라이언트 타임아웃을 넘기는 호출이 1% 섞이면 초당 약 7건으로 떨어진다. payment Pod 를 늘려도 ShedLock 때문에 실행은 한 Pod 에서만 돈다. 부하 스크립트는 결제를 부르지 않아 결제 정합성의 근거는 단건 테스트와 Toss 테스트 환경 1건뿐이다. 행 claim 작업 큐로 바꾸는 dispatch(ADR-0050 선행, 환불 dispatcher 포함)와, PG stub 장애 주입 · 2단계 부하로 고치기 전후와 불변식(주문당 승인 1회 이하 · 고아 과금 0 · 상태 일치 · 미확정 0)을 GKE 에서 잰다 | 2026-12-15 결제 실패 검증 범위 검토 · 계획 `docs/plans/D-129.md` · 관련: D-128 · ADR-0023 · ADR-0034 · D-024 | 🔄 진행 중(PR-A 하네스 · ADR 초안 [#281](https://github.com/Kimgyuilli/PeekCart/pull/281) · PR-B 승인 작업 큐 [#282](https://github.com/Kimgyuilli/PeekCart/pull/282) · PR-C 환불 작업 큐 · PG 시간 예산 [#283](https://github.com/Kimgyuilli/PeekCart/pull/283). P8 하네스 관통은 GKE 세션으로 이동. 세션 선행: D-128 P5, `d129-run.sh` lag 조회를 측정 격리 노드의 도구 Pod 로 옮기기(#288 과 같은 결함), pg-stub 노드 역할(§5)) |
| D-130 | CI / Build | **CI 의 Gradle 의존성 캐시가 job 별 의존성을 담지 못해 main CI 가 Maven Central 429 로 6회 연속 실패했다** — test shard 7개와 guards 가 `setup-java` 의 gradle 캐시 키 하나를 함께 쓰는데, 키가 맞으면 다시 저장하지 않아 2026-12-08 에 먼저 끝난 job 의 의존성(249MB)만 남았다. 나머지 job 은 run 마다 빠진 의존성을 받다가 429 로 실패했고, `gate` 실패로 `publish` 를 건너뛰어 GHCR 이미지가 나오지 않았다. Dockerfile 의존성 레이어는 `dependencies` 리포트 태스크라 pom 만 받고 jar 는 받지 않으며(로컬 실측 pom 462 · jar 23), 실패를 `|| true` 로 숨긴다. 처분: job 별 캐시 키(`actions/cache`)와 jar 까지 받는 의존성 레이어로 고친다 | 2026-12-15 D-128 P4 세션 사전 확인(main CI `59438d95` 실패) · 계획 `docs/plans/D-130.md` · 관련: D-128 | 🔄 진행 중(job 별 캐시 · jar 의존성 레이어 · 429 재시도 · 선행 결함 2건 [#286](https://github.com/Kimgyuilli/PeekCart/pull/286). 남은 것: 캐시가 빈 이미지 빌드가 Maven Central 제한에 걸리면 429 로 실패한다. CI 환경 문제라 실패 job 재실행으로 운영하고, 자주 반복되면 runner 캐시를 `GRADLE_RO_DEP_CACHE` 로 Docker 빌드에 넘기는 안이나 미러를 다시 본다) |
| D-132 | Order / DB Pool | **RPS 170 주문 부하에서 order-service Hikari 풀(기본 10)이 차면 부하 동안 회복하지 못한다** — 2026-12-15 D-128 P4 세션(역할별 배치, 노드 포화 없음)의 w1 · c3 부하 중 active 10/10, pending 최대 191 · 190, 커넥션 획득 평균 0.51~0.55초였고 `/api/v1/orders` · `/api/v1/cart/items` 서버 평균이 0.58~0.61초(다른 run 0.02초), c3 HTTP p95 가 1.87초였다. w2(40) · s3(63)는 일부만 기다렸고 c1 · c2 · s1 · s2 는 0 이며, c2 도 active 9 였다. CPU 스로틀은 0.002 이하다. 같은 풀을 쓰는 outbox 발행도 늦어져 c3 의 주문 생성 이벤트 발행 대기 p50 이 4.7초(다른 run 0.57~0.85초)였다. 동기 경로가 풀 한도 바로 아래에서 돌아 흔들림 하나로 대기열이 생기면 부하 동안 회복하지 못하는 것으로 읽으며 원인은 확인하지 않았다. 요청당 커넥션 점유 시간과 풀 크기를 재고 정할지, D-128 P6(W 조건 1회)의 유입에 영향을 주므로 그 전에 다룰지 정한다 | 2026-12-15 D-128 P4 세션 · `loadtest/reports/2026-12-15/session-timeline.md` 16:33 · `loadtest/reports/2026-12-15/grafana/d078-2-s3-c0-*-saga-p18.json` · 관련: D-128 | 🔄 진행 중(P1~P4 원인 분석 · 동기 경로 문장 감축 · 동기 수요 항 18 · 부하 구간 CPU 수집 [#293](https://github.com/Kimgyuilli/PeekCart/pull/293), 계획 `D-132`. 원인: 동기 수요가 풀 10 의 61~69% 를 늘 쓰고 점유는 커밋과 왕복 약 10회로 정해진다. c3 점유 증가 중 약 6ms 는 미해결. 다음: 풀 크기는 D-128 PR-B4, P5 판정(pending 최대 0)은 D-128 P6) |
