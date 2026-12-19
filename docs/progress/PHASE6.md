# Phase 6 진행 보고서 — 수요 기반

> Phase 6 작업 이력, 주요 결정 사항, 이슈 기록
> 작업 상태 추적은 `docs/TASKS.md §개발 부채 / 작업`

---

## Phase 6 은 무엇이 다른가

Phase 6 도 Phase 5 와 같은 수요형이다. 순서표·작업 목록·Exit Criteria 를 두지 않고, 필요하다고 판단한 시점에 항목을 추가하고
그때 착수한다. 추적 축은 `docs/TASKS.md` 의 D- 단일 표이고 번호는 이어 쓴다(see ADR-0047).

Phase 5 와 다른 점은 셋이다:

1. **단계를 닫는 규칙과 이월 규칙이 처음부터 있다.** 단계는 사용자 결정으로 닫고 그 결정을 ADR 로 남긴다. 단계를 바꿀 때 열린
   행은 ID·본문·상태를 그대로 `docs/TASKS.md` 에 두고, 새 단계 파일의 이월 표가 그 시점의 상태를 적는다. 단계를 닫는 PR 의
   기록은 닫히는 단계 파일 끝의 종결 엔트리에 둔다
2. **문서 구조가 정리된 상태로 시작한다.** 문서의 위치와 역할은 `docs/README.md` 맵에 있다. Phase 5 마감 정리(D-116)가 맵을
   만들고 Layer 1 을 현행으로 다시 썼다
3. **엔트리 형식과 방향이 하나다.** `## YYYY-MM-DD — <제목>` 한 형식으로 오래된 것부터 아래로 쌓는다. 다이제스트가 날짜 있는
   `## ` 헤딩을 엔트리로 세므로 틀 절(이 절, 이월 항목, 작업 이력)의 헤딩에는 날짜를 넣지 않는다

## 이월 항목 (Phase 5 → 6)

이월 시점(2026-10-27)의 상태다. 현황은 `docs/TASKS.md` 가 정본이다. D-116 은 Phase 5 의 마지막 PR 에서 완료 행으로 옮기므로
넘기지 않는다.

| ID | 영역 | 이월 시 상태 |
|---|---|---|
| D-065 | DLQ / Replay | ⏸ 보류(2026-10-25 사용자 결정). 남은 것은 ③ 운영 몫과 ④ 운영 표본 |
| D-078 | Performance / Measurement | ◐ 부분 완료. 남은 것은 ⑦ 결제 콘솔 확인(사용자 직접) |
| D-084 | Payment / Operations | ⏸ 보류(2026-10-25 사용자 결정). 재개 조건은 영구 404 의 PG 발급 무과금 증빙 원천·형식 확보 |
| D-108 | Performance / Measurement | ◐ 부분 완료. 남은 것은 ③ base·운영 프로브 정책(2026-10-25 사용자 결정으로 범위 밖) |
| D-109 | Product / Cache | 🔲 대기. ⑤ 의 GKE 검증이 전제한 "D-108 과 같은 과금 세션"은 #250 세션 범위에 들지 않았다. 검증 방법은 착수할 때 다시 정한다(see ADR-0047) |
| D-110 | Performance / Saga | 🔲 대기 |
| D-111 | Inventory / Concurrency | 🔲 대기 |
| D-112 | Payment / Messaging | 🔲 대기 |
| D-113 | Product / Inventory | 🔲 대기 |
| D-114 | Infra / Measurement | 🔲 대기 |
| D-115 | Loadtest / Harness | 🔲 대기 |

부채 ID 없이 넘기는 판단 항목이다. D- 행을 만들지 않고 사용자 결정을 기다린다.

- 측정 run 의 kafka-lag export 7개(2.2MB)를 남길지. D-116 P1 이 결정 1-3 의 범위 밖으로 보고 남겼다(#251 확인 요청)
- 쓰이지 않는 분산 락 코드(`DistributedLockManager`·`RedissonConfig`·lease 테스트)를 지울지(#256 확인 요청 6)
- ERD·API·토픽·ADR 색인 대조를 lint 로 둘지(#256 확인 요청 7)
- `loadtest/scripts/d002bc-order-create.js` 의 setup 은 순차 로그인이라 USERS 를 늘리면 k6 기본 60초 setup 제한에 걸린다. D-078
  재측정은 이 스크립트를 쓰지 않아 고치지 않았고 추적 행이 없다(`docs/plans/done/D-078-remeasure-plan.md` §9, 계획 `D-116` §6)

---

## 작업 이력

> 엔트리 형식: `## YYYY-MM-DD — <제목>`. 오래된 것부터 아래로 쌓는다(see ADR-0047).

## 2026-10-27 — 루트 README 포트폴리오 개편

[PR259](https://github.com/Kimgyuilli/PeekCart/pull/259) · 계획 `D-117`.
루트 README 를 결과 수치와 대표 사례 중심으로 다시 썼다. 맨 위에 GKE 측정 결과 표와 HPA 그래프, mermaid 시스템 구성도와
주문 사가 시퀀스를 두고, 대표 사례 네 편(MySQL CPU 상한, 재고 경로의 분산 락 제거, outbox 발행 설정, 메시징 신뢰성)을 ADR 과
증적으로 연결했다. 출발점은 2026-10-22 레퍼런스 분석이고, 그때 부족했던 측정은 D-078 로 마쳤다.

- 수치는 증적 원문과 대조한 값만 실었다. 미해결 수치(D-110~D-115 의 사가 왕복 지연, DLQ 비율 등)는 싣지 않기로 사용자가 정했다.
- 문체는 `../blog` 의 blog-post-pipeline humanize 절차로 검사했다(humanize-korean light, 위험도 low). ADR 번호는 README 의
  탐색 링크라 두고 나머지 지적은 반영했다. humanize 가 지운 쉼표 가운데 긴 문장에서 주어가 바뀌는 8곳은 체크리스트 규칙대로 남겼다.
- 검증: 링크 48개, 수치 주장 37건, 다이어그램 화살표 14개를 검사기마다 실패를 먼저 주입해 동작을 확인한 뒤 통과했다.
  `lint:post` 는 ADR 번호 12건 밖에 error 와 warn 이 없다.
- 같은 PR 에서 블로그 글 링크를 더했다(사용자 추가 요청). 사례 A·B·D, 모놀리식에서 MSA 로 절, 개선 표에 PeekCart 학습 기록
  글 9개를 걸었다. 링크마다 HTTP 200, 앵커 id, 회차를 확인했고 글 원문에 README 수치가 그대로 있다. 분산 락을 전제로 한
  학습 기록 9 와 19 는 ADR-0025 이전 판단이라 걸지 않았다.

미충족과 범위 밖:
- `docs/02-architecture.md` 의 다이어그램은 토픽 4개만 그린다. README 다이어그램은 코드에서 새로 뽑았고 02 정합은 따로 다룬다.
- 분산 락 잔존 코드 삭제는 이월 판단 항목에 그대로 있다.
- 블로그 연재 전체 링크는 두지 않았다. 블로그 20~33 에 `peekcart` 태그가 없어 태그 페이지가 0~19 와 회고만 보여 준다.
  사례 C 에 맞는 글은 아직 없다.
- D-117 행은 이 PR 에서 처음 등록한 ID 라 같은 PR 에서 TASKS-done 으로 옮기지 못했다(`docs-preservation-check.py` 의
  새 ID 규칙). 상태 칸에 PR 링크만 달았고, 완료 이동은 머지 뒤 계획서 아카이브와 함께 한다.
- humanize-korean 의 golden 검사가 README 의 날짜 조각 "26)" 을 각주로 읽어 원문끼리 비교해도 FAIL 을 낸다. 이번 판정은
  오탐으로 보고 finalize 를 생략했다.

## 2026-11-13 — 측정 하네스의 멈춤과 오판 차단

[PR261](https://github.com/Kimgyuilli/PeekCart/pull/261) · 계획 `D-115`.
2026-10-26 세션에서 드러난 하네스 문제를 고쳤다. `d078-s3-run.sh` 는 MySQL·Kafka 호출마다 `CALL_TIMEOUT`(기본 300초)에서 끊고,
초기화가 실패하거나 시간을 넘기면 exit 4 로 끝난다. lag 조회가 비거나 실패하면 0 이 아니라 `?` 로 보고 배수를 계속 기다린다.
`d026-run-block.sh` 워밍업 SQL 의 컬럼 오류(`quantity` → `stock`)를 고치고 실패하면 블록을 멈춘다. 세션 스크립트에만 있던 캡처
실행기와 S2 블록 기록을 `d078-capture-shots.sh`·`d078-s2-block.sh` 로 옮겼다(2026-11-13 사용자 결정).

- 시간 제한 범위를 초기화에서 run 스크립트의 MySQL·Kafka 호출 전체로 넓혔다. 디스크가 가득 차면 배수 루프의 조회도 같은
  이유로 멈춰 `DRAIN_LIMIT` 검사에 닿지 못한다.
- 검증: 가짜 `kubectl`·Chrome 으로 정지·빈 출력·컬럼 오류를 주입했다. 고치기 전 스크립트에서 각 실패가 재현되는지 먼저 보고,
  고친 뒤 exit 코드와 경고 줄을 확인했다.

미충족과 범위 밖:
- 실제 GKE 세션에서는 아직 돌리지 않았다. 다음 측정 세션이 첫 실사용이다.
- 시간 초과 때 끊는 것은 로컬 `kubectl` 이고 MySQL 서버 쪽 쿼리는 계속될 수 있다. exit 4 면 다음 run 전에 DB 상태를 확인한다.
- shellcheck 는 로컬에 없어 돌리지 않았다.

## 2026-11-13 — 상품 조회 캐시의 로딩 묶기와 장애 시 Pod 사본 응답

[PR262](https://github.com/Kimgyuilli/PeekCart/pull/262) · 계획 `D-109` · ADR-0046 D2~D6 구현.
`ResilientRedisCache` 가 Redis 캐시를 감싸 `@Cacheable(sync = true)` 의 `get(key, loader)` 에서 처리한다. 같은 키 miss 는 Pod 안에서
한 로딩으로 묶고(기다림 상한 3초, 넘으면 `PRD-005`), 재고는 soft 3초 뒤 한 요청만 갱신하며 상한에 거절되면 hard 5초 안에서 기존 값을
낸다. Redis 가용성 오류 때는 허용 범위(정보 30분, 목록 10분, 재고 5초) 안의 Pod 사본으로 응답한다. DB 진입 상한 1(ADR-0037)과
advice 순서는 그대로다.

- 값의 나이를 DB 를 읽은 시각으로 재려고 Redis 값을 `CacheEnvelope` 로 싼다. 같은 키에 새 형식을 쓰면 롤링 배포 중 옛 Pod 가
  `SerializationException`(500)을 내므로 키 접두사를 `cache:v2:` 로 바꿨다. 배포 중 evict 가 서로의 키를 지우지 못하는 창은 런북 §6.3 에 적었다.
- Boot 의 캐시 메트릭 바인딩은 감싼 캐시를 알아보지 못한다. `CacheMeterBinderProvider` 를 따로 등록해 `cache_gets_total`(S7)을 유지했다.
- 기다림 상한 3초는 ADR 에 없던 값이다. 로딩이 멈췄을 때 같은 키 요청이 요청 스레드를 다 쓰지 않게 한다.
- 검증: 옛 캐시 코드로 새 통합 테스트 7건이 실패하는 것을 먼저 확인했다. 바인더 빈을 빼면 S7 테스트 2건이 실패한다.
  product-service 270건 0 실패.

미충족과 범위 밖:
- GKE 측정(캐시 ON 고부하 503 비율, Redis 중단 시 DB 조회 수)은 다음 과금 세션으로 넘긴다. D-114 가 선행이다. D-109 는 부분 완료다.
- 무응답 Redis 에서는 사본을 내기 전에도 요청마다 명령 타임아웃을 한 번 기다린다. 회로 차단기는 ADR-0046 범위 밖이다.
- 새 지표의 Grafana alert 는 GKE 측정 값을 본 뒤 정한다.

## 2026-11-13 — Docker 29 러너의 원격 이미지 검사 수정

[PR263](https://github.com/Kimgyuilli/PeekCart/pull/263) · 계획 `D-118`.
`ubuntu-latest` 가 ubuntu-26.04(Docker 29.4.2)로 바뀐 뒤 main push 의 이미지 publish 6개가 실패했다. containerd 이미지 저장소에서는
`docker image inspect .Id` 가 manifest digest 라, 기록 ID 를 원격 config digest 와 비교하던 `ci-image-identity.sh verify-remote` 가 같은
이미지를 불일치로 판정했다. 검사가 `docker info` 의 `DriverStatus` 로 저장소를 판정해 containerd 면 push manifest digest 와 비교한다.

- 검사가 서비스마다 `docker info` 를 한 번 더 부르므로 `ci-publication-state-selftest.py` 의 docker 호출 수 단정(18회)을
  manifest 조회 18회와 저장소 확인 6회로 나눴다. 첫 PR CI 가 이 단정에서 실패했다.

미충족과 범위 밖:
- publish 는 PR CI 에서 돌지 않는다. 실제 확인은 머지 뒤 main push CI 다.

## 2026-11-14 — 부하 중 order outbox 발행 저하의 경계 분리

[PR264](https://github.com/Kimgyuilli/PeekCart/pull/264) · 계획 `D-110` · ADR-0045 재검토 조건 1·2.
2026-10-26 GKE 에서 order outbox 가 부하 60초 동안 초당 약 15건만 발행하고 부하 뒤 약 71건으로 빠졌다. 조건 2(자원 경계 먼저)에 따라
opt-in probe `OrderPoolContentionLocalProbeTest` 로 실제 장바구니 추가와 주문 생성 64개 스레드 아래 실제 poller 의 발행률을 쟀다.
풀 10·20·64 에서 부하 중 발행비(부하 중 ÷ 배수 발행률)는 0.03·0.04·0.13 이었다. 풀 64 에서 획득 대기는 0.9ms 로 사라졌지만 점유가
13ms 에서 61ms 로 늘었다. poller 는 이벤트마다 트랜잭션을 쓰는 순차 클라이언트라 포화된 공유 자원을 부하 스레드와 같은 몫으로 나눠 쓴다.

- 결론: 풀 상향과 poller 전용 풀은 단독 수정안이 아니다. B(비동기 pipelining)는 저장 횟수를 줄이지 않아 별도 ADR 을 쓰지 않는다.
  이벤트당 트랜잭션을 줄이는 C(저장 묶기)를 ADR 후보로 D-119 에 넘겼다.
- 테스트 프로파일의 `show-sql` 이 64개 스레드에서 `System.out` 으로 직렬화되어 점유를 부풀렸다. probe 에서 껐고 그 run 은 버렸다.
- 판정 규칙은 계획서 §3 에 결과 전에 고정했다. 1차 결과(풀 64 에서도 회복 안 함)는 규칙에 없던 경우라 재실행 전에 J4 를 더했다.
- 검증: 3 run 모두 풀 크기 단언, 타이머와 DB 발행 수 대조, poller 를 끈 음성 대조, 반복별 정합성을 통과했다. `./gradlew test` 1,525개 0 실패.
- 같은 PR 에서 D-118 계획서를 아카이브하고 완료 행을 옮겼다.

미충족과 범위 밖:
- 점유 증가가 DB 쪽인지 앱 쪽인지(J4)는 미판정이다. 공유 Testcontainers MySQL 은 기본 `my.cnf`(buffer pool 16M, redo 5M, binlog 없음,
  `performance_schema` 없음)라 `performance_schema` 계측 run 3개가 모두 실패했고, 설정은 전 통합 테스트에 영향이라 바꾸지 않았다. GKE 확인은 D-119(D-114 선행).
- 주문번호(날짜 + 32비트)가 같은 날 1만 건에서 약 1.2% 확률로 충돌해 500 이 된다. D-120 으로 등록했다.


## 2026-11-14 — 재고 비관적 락 승격 게이트의 허용 범위

[PR265](https://github.com/Kimgyuilli/PeekCart/pull/265) · 계획 `D-111` · ADR-0048(신규), ADR-0025 Alternative C.
ADR-0025 는 낙관락 충돌률 또는 DLQ 유입이 허용 범위를 넘으면 C 로 승격한다고 적었지만 허용 범위에 숫자가 없었다.
2026-10-25 UTC 세션(D-108 §5)의 contend 유효 run 은 DLQ/주문 0.049%·0.069%(중앙값 0.059%)였고 무효 run 은 0.071%·0.082% 였다.

- 결정: contend 유효 run 2개 이상의 DLQ/주문 중앙값이 0.15% 를 넘으면 C 승격 절차를 시작한다. 충돌률(주문 대비 0.6~0.9%)은 기록만 한다.
  0.15% 는 기준선의 약 2.5배다. run 당 DLQ 5~8건의 Poisson 잡음에서 0.1% 는 기준선 그대로여도 run 1개 약 4.3%, 2개 중앙값 약 1.2% 확률로 넘는다.
- 현재 판정: 미달이라 승격하지 않는다. 넘으면 C 의 DB 비용을 같은 시나리오로 잰 뒤 D1 부분 무효화 ADR 을 쓴다.
- 판정이 무효가 되는 변경: 동시 writer 수(파티션·replicas·listener concurrency), 예약 트랜잭션 구성, 재시도 예산과 backoff, contend 상품 수.
- 검증: ADR 표 수치를 `s3/c0` 원자료에서 다시 셈해 일치했고, 판정 규칙에 값을 주입해 단일 초과·중앙값 초과·표본 부족이 갈리는 것을 확인했다.
- 같은 PR 에서 D-110 계획서를 아카이브했다.

미충족과 범위 밖:
- 0.15% 에는 외부 근거(SLO)가 없다. 기준선 표본은 유효 run 2개다.
- 게이트 계산을 측정 하네스에 넣지 않았다. 다음 contend 세션 계획서가 ADR-0048 산식을 인용해야 한다.

## 2026-11-15 — payment 예약 결과 선도착의 marker 영속

[PR266](https://github.com/Kimgyuilli/PeekCart/pull/266) · 계획 `D-112` · 관련 ADR-0012 §D3·D4, ADR-0016.
payment 는 Payment 가 없는 예약 결과를 결제 없음(`PAY-003`)으로 blocking 재시도했다. 선행 결제 생성이 DLQ 로 간 주문은 풀리지 않는데
D-108 세션에서 134건이 건마다 30~60초씩 약 1.5시간 동안 예약 결과 소비를 막았다.

- 결정: non-blocking 재시도 토픽(새 토픽·순서 상실)과 선행 DLQ 판별(원장 쓰기 실패 시 못 찾음) 대신, 취소 marker 와 같은 방식으로
  예약 결과를 `payment_reservation_results`(V17)에 영속하고 `order.created` 처리 때 결제 준비로 적용한다(사용자 결정 2026-11-15).
  선행 `order.created` DLQ 하나만 replay 해도 결제 준비까지 복구된다.
- 경합: 두 consumer group 이 같은 주문을 동시에 처리하므로 예약 결과 쪽은 Payment 를, 생성 쪽은 Payment INSERT 뒤 marker 를 잠금 조회한다.
  marker 는 잠금 조회로 받은 엔티티를 PK 로 지운다. 파생 `deleteByOrderId` 는 스냅숏 SELECT 라 스냅숏 이후 커밋된 행을 지우지 못한다.
- 검증: 한쪽을 커밋 전에 세운 두 순서의 통합 테스트가 결제 준비와 marker 0행을 DB 로 확인한다. 각 잠금을 빼면 해당 순서가 실패했다.
  `./gradlew test` 1,530개 실패 0.
- 같은 PR 에서 D-111 계획서를 아카이브했다.

미충족과 범위 밖:
- 기존 취소 marker 경로의 같은 경합은 D-121 로 등록했다.
- 고아 주문의 예약 marker 는 남는다(정리 스케줄러 없음). 부하 환경에서 파티션 차단 해소는 재현하지 않았다.

## 2026-11-16 — sweeper 다건 회수의 재고 복구 유실

[PR267](https://github.com/Kimgyuilli/PeekCart/pull/267) · 계획 `D-113` · 관련 ADR-0012 §D3.
D-108 세션의 디스크 가득 참 복구 뒤 product 1 재고가 원장 기대값보다 1 적었다. 커밋 정지 경로를 재현하기 전에 재고 복구 경로를
코드로 추적했고, 만료 예약 회수에서 같은 모양의 결함을 찾았다.

- 원인: `sweepExpiredLeases` 는 여러 예약을 한 트랜잭션에서 회수한다. `markReleasedIfReserved` 는 `clearAutomatically` 만 있고
  JPQL bulk UPDATE 의 auto flush 는 `stock_reservations` 만 보므로, 직전 건의 `inventories` 변경이 flush 되지 않은 채 버려진다.
  N 건을 회수하면 마지막 1건분만 복구된다.
- 결정: 범위를 결함 수정으로 줄였다(사용자 결정 2026-11-16). `flushAutomatically = true` 를 더해 같은 리포지터리의 native UPDATE 와 맞췄다.
- 검증: 만료 예약 3건 회수 통합 테스트가 수정 전 코드에서 기대 100, 실제 80 으로 실패하고 수정 뒤 통과한다. `./gradlew test` 1,531개 실패 0.
- 같은 PR 에서 D-112 계획서를 아카이브했다.

미충족과 범위 밖:
- 세션에 sweeper 실행 기록이 없어 그 세션의 diff −1 이 이 결함 때문인지는 증명하지 못했다. 커밋 정지 장애 주입 재현은 하지 않았다.
- `markConfirmedIfReserved`·`markCompensatedIfAbsent` 도 `clearAutomatically` 만 있다. 지금 호출 경로에는 앞선 엔티티 변경이 없어 유실이 없다.
- `saga-contract-matrix.tsv` 의 `SAGA-SWEEPER-LEASE-RECLAIM` 증거는 mock 단위 테스트라 이 결함을 잡지 못했다. 행은 바꾸지 않았다.

## 2026-11-16 — 측정 볼륨 크기와 Kafka 로그의 PVC 연결

[PR268](https://github.com/Kimgyuilli/PeekCart/pull/268) · 계획 `D-114` · 증거 `loadtest/reports/2026-10-26/session-issues.md` 1·2·10.
D-108 재측정 세션에서 MySQL 볼륨이 가득 찬 원인 세 가지를 처분했다.

- Kafka: 세션 기록은 "log.dirs 가 없어 이미지 기본 경로에 쓰는 것으로 보인다"였다. `apache/kafka:3.8.1` 을 base 와 같은 env 로 띄워
  `/tmp/kafka-logs` 에 쓰는 것을 확인했다. 측정 환경만이 아니라 모든 환경에서 Pod 재시작 때 토픽과 offset 이 사라지는 상태였다.
  base 에 `KAFKA_LOG_DIRS=/var/lib/kafka/data/logs` 와 `fsGroup: 1000` 을 넣었다. 볼륨 뿌리의 `lost+found` 는 LogManager 기동을 막고,
  PD 뿌리는 root 소유라 uid 1000 이 하위 경로를 만들지 못한다. 둘 다 로컬 docker 실패 주입으로 재현했다.
- MySQL: binlog 설정은 커밋 경로를 바꾸므로 그대로 두고 측정 overlay `gke-d002bc` 에서 `mysql-pvc`·`kafka-pvc` 를 10Gi 로 올렸다(사용자 결정 2026-11-16).
- 예산 점검: payment 는 초기화하지 않고 예산에 넣는다. `d078-s3-run.sh` 가 run 전에 두 볼륨 여유를 보고 `MIN_FREE_MIB`(기본 1024)보다 적으면
  exit 5 로 멈춘다. run 전과 초기화 뒤 사용량을 `disk.tsv` 로 남긴다. 계획 단계 점검은 plan-blindspots B14 로 남겼다.
- 검증: 렌더 diff, 스텁 기반 가드 실패 주입, CI policy lint 51개, `scripts/*-lint.sh` 24개. Java 변경은 없다.
- 같은 PR 에서 D-113 계획서를 아카이브했다. S 등급이라 audit 이 없어 계획서에 PR 링크가 없었다.

미충족과 범위 밖:
- GKE 실환경에서 fsGroup·하위 경로 동작은 확인하지 않았다. 다음 과금 세션 첫 배포에서 확인한다.
- 운영 overlay Kafka 가 보존 정책 없이 1Gi PVC 에 쓰게 됐다. D-122 로 등록했다.
- 다음 측정부터 Kafka 가 노드 부트 디스크가 아닌 별도 PD 에 쓴다. 과거 기준선과 측정 조건 하나가 다르다.
- S 등급 계획서는 audit 이 없어 `plans-archive.sh` 가 PR 을 찾지 못하고 보류로 남긴다. 이번에는 손으로 링크를 적었다.

## 2026-11-19 — outbox 발행 상태의 사이클 단위 기록

[PR269](https://github.com/Kimgyuilli/PeekCart/pull/269) · 계획 `D-119` · ADR-0049 · 증거 `docs/evidence/D-119/README.md`.
D-110 이 남긴 부하 중 order outbox 발행 굶음을 저장 묶기(ADR-0045 Alternative C)로 처분했다.

- poller 는 ack 받은 이벤트마다 detached merge 로 저장해 이벤트 한 건이 커넥션 획득과 커밋 한 번이었다. ack 받은 id 를 모아
  사이클 끝에 `UPDATE ... WHERE id IN (...)` 한 문장으로 기록하도록 바꿨다. 실패 경로는 이벤트별 저장 그대로다. 4서비스 공유 poller 라 함께 바뀐다.
- 실패 의미: 기록 실패나 ack 뒤 사망 시 그 사이클의 ack 전부가 다시 발행된다. 중복 범위 상한이 1건에서 `batch-size`(500)다.
  at-least-once 와 소비 멱등(ADR-0020 D1)은 그대로다. `published_at` 은 기록 시각이 됐다.
- 로컬 판정(결과 전 고정): 같은 세션 풀 10 따라잡기 비율이 기준 코드 0.017, 변경 0.986 이다(K1). 풀은 그대로 포화돼 있었다(pending 평균 53).
  변경 코드는 부하 뒤 backlog 가 한 사이클 안팎이라 D-110 의 발행비(부하 ÷ 배수)를 용량으로 읽지 않는다.
- 검증: `./gradlew test` 1538 테스트 실패 0, lint 24개와 CI policy lint 통과. 단위·통합 테스트는 결함·주입 제거로 실패하는 것을 확인했다.
- 범위 변화: 사용자 결정(2026-11-19)으로 GKE J4 를 다음 과금 세션으로 넘기고 구현과 로컬 판정을 더했다. 같은 PR 에서 D-114 계획서를 아카이브했다.

미충족과 범위 밖:
- GKE J4(점유 증가가 MySQL 서버 안인지 앱 CPU 인지)와 GKE 에서의 효과는 재지 않았다. D-119 를 부분 완료로 두고 다음 과금 세션에서 잰다.
- 다음 측정부터 `published_at` 기반 발행 대기(`d078-outbox-latency.sql`)가 한 사이클 이하로 길게 나온다. 다음 측정 계획의 전제표(B13)에 적는다.
- 계획 단계 코드 검증이 D-075 probe 의 repository 구현체를 놓쳤다. 컴파일이 잡으므로 규율로 남기지 않는다.

## 2026-11-20 — 주문번호 접미사의 64비트 확대

[PR270](https://github.com/Kimgyuilli/PeekCart/pull/270) · 계획 `D-120` · 출처 `docs/evidence/D-110/README.md` §측정 밖 관찰.
날짜와 32비트 접미사로 만든 주문번호가 같은 날 충돌해 주문 생성이 500 으로 실패하던 문제를 번호 공간 확대로 처분했다(사용자 결정 2026-11-19).

- 접미사를 `SecureRandom.nextLong()` 의 16 hex(64비트)로 바꿨다. UUID 앞 16 hex 는 v4 버전 니블이 고정이라 60비트가 되어 쓰지 않았다.
- 번호는 order 가 만들고 이벤트·응답·알림 문구로 전달만 된다. 파싱·길이 검사가 없고 컬럼이 `VARCHAR(50)` 이라 스키마 변경은 없다.
- 검증: `:order-service:test` 448 테스트 실패 0. 생성기를 8 hex 로 되돌리거나 UUID 16 hex 로 바꾸면 새 테스트가 실패한다.
- D-119·D-121·D-122 와 병렬 레인(서브에이전트)으로 진행했다.

미충족과 범위 밖:
- 충돌 확률은 0 이 아니다(하루 6만 건 약 1e-10). 충돌하면 여전히 500 이다.
- `OrderPoolContentionLocalProbeTest` 의 주문번호 충돌 계수는 사실상 0 이 됐다. 남길지는 정하지 않았다.

## 2026-11-20 — 취소 선도착 marker 의 잠금 조회

[PR271](https://github.com/Kimgyuilli/PeekCart/pull/271) · 계획 `D-121` · 출처 D-112([#266](https://github.com/Kimgyuilli/PeekCart/pull/266)) §미해결.
두 consumer group 이 같은 주문의 `order.created`·`order.cancelled` 를 겹쳐 처리하면 취소 marker 가 남고 Payment 가 PENDING 으로 생기던 경합을 막았다.

- 생성 쪽: Payment INSERT 뒤 취소 marker 를 잠금 조회하고 있으면 `cancelBeforePayment` 후 엔티티로 PK 삭제한다. 파생 `deleteByOrderId` 는 지웠다.
- 취소 쪽: 비잠금 조회가 비었을 때만 잠금 조회로 다시 본다. D-112 처럼 늘 payment 를 먼저 잠그면 환불 확정 경로(환불 행 잠금 뒤 payments 갱신)와 순서가 반대가 되어 교착할 수 있어 이 형태로 정했다(사용자 결정 2026-11-19).
- 검증: 새 통합 테스트 두 순서가 수정 전 코드에서 실패하고 수정 뒤 통과했다. 재조회 제거·`@Lock` 제거·파생 삭제 복귀를 각각 넣으면 해당 순서가 실패한다. `:payment-service:test` 361 테스트 실패 0.

미충족과 범위 밖:
- 교착 분석은 코드와 InnoDB 잠금 규칙을 읽은 결과이고 테스트로 재현하지 않았다.
- 선도착 취소가 있는 주문의 Payment 는 PENDING INSERT 뒤 같은 트랜잭션에서 CANCELLED 로 바뀌어 version 1 로 커밋된다.
- 새 통합 테스트의 경합 helper 는 D-112 테스트와 같은 코드를 복제했다.

## 2026-11-20 — 운영 overlay Kafka 볼륨 증설

[PR272](https://github.com/Kimgyuilli/PeekCart/pull/272) · 계획 `D-122` · 출처 D-114([#268](https://github.com/Kimgyuilli/PeekCart/pull/268)) §미해결.
D-114 가 Kafka 를 `kafka-pvc` 에 연결한 뒤 운영 overlay 가 1Gi 에 쓰던 것을 증설로 처분했다(사용자 결정 2026-11-19, 시간 기준 7일 보존 유지).

- 전제 정정: 선언 토픽 30개는 `KafkaTopicConfigs`(ADR-0020 §D4-1)로 이미 retention·segment 가 작게 묶여 있었다(최대 630MiB). 크기가 묶이지 않은 것은 `__consumer_offsets` 와 KRaft metadata 였다.
- 산정: 로컬 `apache/kafka:3.8.1` 실측(metadata 유휴 증가 초당 143B, offset 커밋 153B)과 `AckMode.RECORD`·컨슈머 그룹 35개로 상한 약 6.0GiB. `gke` 10Gi, `minikube` 2Gi 로 올렸다.
- 배포: GKE `standard-rwo` 는 온라인 확장. minikube hostpath 는 확장이 안 되어 기존 클러스터는 `deploy/kafka`·`pvc/kafka-pvc` 를 지우고 다시 적용한다. PVC 는 줄일 수 없어 롤백은 10Gi 유지다.
- 검증: 11개 overlay 렌더 diff(의도한 2줄만), `test_deploy_overlay.py` 13개(크기 단언 실패 주입 포함), CI policy lint 51개, `scripts/*-lint.sh` 24개.

미충족과 범위 밖:
- GKE 확장과 minikube 거부는 실클러스터에서 확인하지 않았다. 다음 과금 세션 첫 배포에서 확인한다.
- 유입량(초당 170 주문, 주문당 레코드 5개·offset 커밋 11건)은 가정이다.
- `offsets.topic.segment.bytes` 축소는 재검토 조건을 붙여 남겼다(`docs/plans/D-122.md` §미해결).

## 2026-11-20 — CI 간헐 실패의 원인 확인과 처분

[PR274](https://github.com/Kimgyuilli/PeekCart/pull/274) · 계획 `D-123`.
PR #269~#272 병합 중 CI `images`·`test` job 이 코드와 무관하게 실패한 원인을 확인했다.

- 직접 원인: Maven Central 요청 제한. test job 이 `Received status code 429` 를 받았고, 이미지 빌드의 jar 404 와 플러그인 해석 실패도 같은 시간대(2026-11-19 15시 이후)에만 났다. 외부 원인이라 코드로 고치지 않고 재실행으로 처리한다(사용자 결정, 최소 복잡도).
- 시도하고 되돌린 것: 빌드 증거 검사 로직 수정, Dockerfile jar 사전 다운로드와 `--offline`, 재시도 대기 확대, `cache-to` main 전용. 사전 다운로드는 캐시 미스로 매번 다시 돌며 같은 원격 실패를 냈고, `cache-to` 변경은 빌드 증거 검사가 캐시 내보내기 단계를 필수로 요구해 새 실패를 만들었다. 캐시 한도 초과 근거로 쓴 16.46GB 중 15.92GB 는 이 PR 자신의 실행분이었다.
- 남은 변경: #271 이 이름을 바꾼 테스트가 payment baseline fixture 에 반영되지 않아 Flyway contract 워크플로가 실패했다(경로 필터로 #271 에서 돌지 않음). 334건을 유지하고 이름만 교체했다. 이 PR 의 실행이 쓴 GHA 캐시는 지웠다.

미충족과 범위 밖:
- Maven Central 요청 제한이 계속되면 실패 시점의 캐시 사용량부터 측정해 축출과의 관계를 확인한다.
- blob 누락 뒤 재실행으로 끝난 빌드를 빌드 증거 검사가 실패로 보는 문제는 남는다.

## 2026-11-20 — D-078 ⑦ 결제 콘솔 확인

[PR275](https://github.com/Kimgyuilli/PeekCart/pull/275) · 계획 `D-078` ⑦. GCP Billing 콘솔(브라우저)에서 측정 프로젝트 `peekcart-d078` 의 실제 청구를 확인했다.

- 결제 계정 `01001D-E81E39-C489B0`(활성): 2026년 비용은 `peekcart-d078` 한 프로젝트, 콘솔 날짜 10-23 ₩1,461 · 10-24 ₩328 · 10-25 ₩5,908, 합계 ₩7,697(사용 ₩9,365, 무료 등급 등 절감 -₩1,668). 10-26 이후 비용은 0 이라 세션 밖 잔여 과금은 없다. 예산 ₩20,000 안이다.
- 크레딧: Welcome credit(₩406,379)은 2025-07-01~09-30 기간으로 만료됐다. 그래서 위 금액은 크레딧 차감이 아니라 실제 청구다. 콘솔은 이 계정이 2026-10-22 부터 청구된다고 표시한다.
- 2026-10-23 의 "무료 크레딧 계정이라 확인하지 않는다" 는 결정(`D-078-session-plan.md` §7)은 이미 만료된 크레딧을 전제로 했다.
- 2026-09-21(#129) 세션 비용은 활성 계정과 종료된 평가판 계정(`015C72-707B53-300B90`, 2026년 $0) 어디에도 보이지 않아 확인하지 못했다.

## 2026-11-20 — 백엔드 서비스 base 프로브 판정 완화

[PR276](https://github.com/Kimgyuilli/PeekCart/pull/276) · 계획 `D-108-probe-policy` · 출처 D-108 ③.
2026-10-25 부하 측정에서 order-service 의 liveness 가 기본값(timeout 1초, 3회)을 넘겨 재시작된 뒤 측정 overlay 만 완화해 둔 것을 base 정책으로 처분했다(사용자 결정 2026-11-20, 관리 포트 분리와 현행 유지는 기각).

- 값: 백엔드 5개 서비스의 liveness 는 timeout 5초·12회(약 2분), readiness 는 5초·3회(약 30초). liveness 값은 10-26 세션에서 재시작 0 을 낸 측정 overlay 값이고, readiness 가 먼저 판정해 느린 Pod 는 kill 전에 endpoint 에서 빠진다. 실제 교착 복구는 약 30초에서 약 2분으로 늦어진다.
- 측정 overlay: base 와 같아진 liveness 를 patch 에서 뺐다. 측정 order-service 렌더는 그대로이고, 이 overlay 는 `gke` 를 상속해 user·product·payment 는 base 값으로 바뀐다(계획 정정 이력).
- 검증: 3개 overlay 렌더 대조(대상 4필드 밖 차이 없음), 판정 순서, 실패 주입 3건, `scripts/*-lint.sh` 24개.

미충족과 범위 밖:
- 실제 kubelet 동작은 다음 과금 세션 전까지 관측하지 않는다. 재시작 원인(CPU 포화와 Tomcat 스레드 대기)은 분리하지 않았고, 다시 나면 관리 포트 분리를 재검토한다.
- startupProbe(timeout 1초)의 동시 콜드 기동 재시작(10-26)은 범위 밖이다. 반복되면 부채로 등록한다.

## 2026-12-08 — 다음 GKE 측정 세션 계획과 하네스

[PR277](https://github.com/Kimgyuilli/PeekCart/pull/277) · 계획 `D-124` · 닫을 Task: D-109 ⑤, D-119.
D-109 ⑤ 와 D-119 J4 를 한 과금 세션에서 재려고 판정 규칙을 결과 전에 계획서 §3 에 고정하고 run 스크립트를 보강했다. 세션은 아직 돌지 않았다.

- 범위(사용자 결정 2026-12-07): 캐시 ON 고부하 503, Redis 중단 시 DB 조회 수, MySQL 500m 의 캐시 ON 목록, J4, 부하 중 발행비, DLQ 사유별 건수, 첫 배포 확인(D-114, D-122, startupProbe), 부하 중 재시작, run 당 Kafka 증가량. 캐시 OFF run 은 bulkhead 상한 1 에서 의미가 없어 뺐다.
- 하네스: 읽기 셀에 D-109 지표 3개와 product 계정 SELECT 수, `OUTAGE=1`(Redis 0 replica, trap 복구, 복구 실패 시 exit 6 과 블록 중단). S3 run 에 `J4=1` 네 시점 스냅샷, DLQ 사유별 건수, Pod 재시작 기록. 계산 `d124-j4.py`.
- 구현 중 정정: D-109 지표는 첫 증가 때 등록되어 줄이 없으면 0 이다(계획의 `?` 처리라면 D3 거절 0 인 run 이 전부 제외된다). J4 시점은 §3.2 구간에 맞춰 t0 대신 t1 + 5초를 잰다.
- 검증: 스텁 kubectl · gcloud 로 실제 셸을 돌리는 테스트 14개와 계산 테스트 8개, 핵심 분기 13곳 변형 검사, 기존 loadtest 테스트, lint 24개.
- 측정 밖 발견: Redis 장애 때 gateway 의 `FailClosedRedisRateLimiter` 가 외부 상품 조회를 거부해 ADR-0046 D4 의 Pod 사본 응답이 사용자에게 닿지 않는다. D-125 로 등록했다.

미충족과 범위 밖:
- 과금 세션 실행과 결과 기록이 남았다. 하네스는 스텁으로만 검증했고, 실제 첫 실행은 세션의 첫 배포 확인에서 본다.
- loadtest 테스트는 CI 대상이 아니다. D-125 처분은 정하지 않았다.

## 2026-12-09 — GKE 측정 세션 결과와 D-109 · D-119 완료

[PR278](https://github.com/Kimgyuilli/PeekCart/pull/278) · 계획 `D-124` · 닫은 Task: D-109, D-119, D-124 · 등록: D-126, D-127.
2026-12-08 과금 세션 1회로 읽기 스택 R 13 run 과 쓰기 스택 W 워밍업 3 · 측정 4 run 을 돌았다. 판정은 계획서 §3 의 사전 규칙을 따랐고 실행 기록은 계획서 §5 아래에 있다.

- D-109 ⑤: 캐시 ON detail 503 중앙 0.144%(10-25 5.9%), "soft 갱신(D3)이 GKE 에서 만료 겹침 503 을 없앴다". Redis 중단 시 detail 은 DB 조회가 키 수에 묶였고 list 는 Pod 사본으로 응답했다(503 0).
- D-119: J4 비율 중앙 0.479 로 혼합, 부하 중 발행비 중앙 0.989 로 "발행이 수신을 따라간다". ADR-0049 재검토 조건 1 은 열리지 않았다. order outbox 대기 p99 는 136~146초에서 약 1초가 됐다.
- R4 MySQL 500m: 캐시 hit 목록은 MySQL CPU 상한에 반응하지 않았다(블로그 28편 354행 현상 없음).
- D-078 ⑤ 입력: DLQ/주문 contend 중앙 0.039%, 사유는 16건 모두 `Inventory` 낙관락 충돌이다.
- 첫 배포 확인: startupProbe 로 kill 된 컨테이너 0, 부하 중 재시작 0. D-114 하위 경로와 소유, D-122 10Gi 확인.
- 하네스 편차: DLQ `exception_type` 이 래퍼만 남아 측정 run 전에 `d078-s3-run.sh` 에 `exception_message` 별 집계를 더했다. 측정 조건은 같다.
- README: 이벤트 발행 행과 사례 C 에 주문 생성 이벤트 발행 대기와 사가 왕복, 조회 캐시 행에 GKE 캐시 ON 값(배수 없음).

미충족과 범위 밖:
- Redis 중단 중 처리량이 정상의 5~11% 로 떨어졌다. 원인은 확인하지 않았다(D-126).
- D-122 유입 산식과 실측이 3.3배 달라 재산정을 남긴다(D-127).
- R3 규칙 산식의 detail 배경값이 정상 재고 갱신 로딩을 포함해 음수가 나왔다. 원값으로도 판정은 같다.
- D-109 지표 3개의 alert 기준, 결제 콘솔의 실제 청구 확인이 남았다.

## 2026-12-15 — 결제 승인 부하 하네스와 작업 큐 결정 초안 (D-129 PR-A)

[PR281](https://github.com/Kimgyuilli/PeekCart/pull/281) · 계획 `D-129` · 선행: #280(D-128 등록, 미머지). 애플리케이션 코드는 바꾸지 않았다.
결제 승인 dispatcher 의 순차 막힘을 고치기 전에, 결제 경로를 실제 주문 흐름과 PG 장애 주입 아래에서 재는 하네스와 결정 초안을 먼저 넣었다.

- ADR-0050(Proposed): 승인 dispatch 를 행 claim(`FOR UPDATE SKIP LOCKED`) 작업 큐로 바꾼다. 구현과 Accepted 는 PR-B 다.
- PG stub 승인 장애 주입 script 넷(`cpend-charged` · `cpend-void` · `cslow` · `chang`), stub Component, 측정 overlay `gke-d129-payment`.
- k6 `d129-payment-flow.js`, 불변식 대조 `d129-verify.py`(I1~I4, C1~C4, 무효), run 러너 `d129-run.sh`(가드 exit 6 포함).
- 기존 결함 수정: `d002bc-verify.sql` 이 `APPROVAL_HELD` 예약을 재고 점유에서 빠뜨렸다.
- 계획 정정: minikube overlay 는 gateway · user-service 개인키를 Secret Manager CSI 로 받아 minikube 에서 뜨지 않는다. 사용자 지시로 P8(하네스 관통 · 가드 확인)을 GKE 세션의 배포 뒤 S0 전 단계로 옮겼고, 그 세션은 과금 세션 규칙 1 의 예외로 하네스를 클러스터 안에서 고친다. 리허설용 overlay 와 러너의 로컬 k6 모드는 지웠다.
- 검증: stub self-test 11종, k6 모듈 대역, verify · harness · overlay 렌더 시험, lint, `./gradlew test`(Java 변경 없음, 실패 0).

미충족과 범위 밖:
- 하네스는 클러스터에서 한 번도 끝까지 돌지 않았다. GKE 세션의 P8 에서 처음 관통한다.
- PR-B(P9~P11), PR-C(P12~P13), 세션(P14~P15)이 남았다. 세션은 D-128 해결이 선행 조건이다.

## 2026-12-15 — 결제 승인 dispatch 를 행 claim 작업 큐로 전환 (D-129 PR-B)

[PR282](https://github.com/Kimgyuilli/PeekCart/pull/282) · 계획 `D-129` · ADR-0050 Accepted.
ShedLock 실행 하나 안에서 승인 후보를 순차 처리하던 dispatcher 를 작업자 N 개(기본 4)가 `FOR UPDATE SKIP LOCKED` 로 1건씩 claim 하는 작업 큐로 바꿨다. 느린 PG 호출 하나는 작업자 하나만 붙잡는다.

- 착수 전 실측(MySQL 8.0.46): REPEATABLE READ 의 `SKIP LOCKED` claim 은 gap lock 으로 회신 전이와 신규 접수를 막았다. claim 트랜잭션을 READ COMMITTED 로 두고, 기한 지난 대기는 V18 `(status, dispatch_deadline)` 인덱스로 찾는다.
- 작업자는 SmartLifecycle 이고 `app.scheduling.enabled` 를 따른다. 멈춤 신호에 새 claim 을 멈추고, 끝나지 못한 건은 CLAIMED 로 남아 reconcile 이 닫는다.
- 검증: 실제 MySQL 통합 테스트 5개(막힘 해소 · 건너뛰기 · 회신 경합 · 주문당 1회 · 종료)와 계획서의 주입 3개(N=1, SKIP LOCKED 제거, READ COMMITTED 제거)가 각각 실패하는 것을 확인했다. 전체 1550 테스트 0 실패, flyway 계약 lab 통과.

미충족과 범위 밖:
- N 기본값 4 는 GKE 세션의 S0 실측으로 다시 확인한다. 실제 Toss 의 동시 호출 한도는 확인하지 않았다.
- 환불 dispatcher 와 승인 reconciliation 잠금 시간은 PR-C 다.

## 2026-12-15 — 환불 dispatch 작업 큐 전환과 PG 시간 예산 검증 (D-129 PR-C)

[PR283](https://github.com/Kimgyuilli/PeekCart/pull/283) · 계획 `D-129` · ADR-0050 Update Log · ADR-0018 부분 대체(D3 의 ShedLock dispatcher).
PR-B 와 같은 결함이 남은 두 곳을 고쳤다. 환불 dispatcher 는 승인과 같은 행 claim 작업 큐(작업자 기본 2)가 됐고, 작업자 수명 코드는 `DispatchWorkers` 로 묶었다.

- PG 타임아웃 소유를 `app.refund.pg-timeout` 에서 `toss.payments.timeout` 으로 옮겼다. `PgTimeBudget` 이 실행기의 호출 구성대로 최악 시간을 세고 환불 claim lease 와 환불 · 승인 reconciliation 의 ShedLock 잠금을 부팅 시 검증한다.
- 예전 환불 검증식이 빠뜨린 "이미 취소됨" 뒤 조회와 reconcile 선행 조회를 넣었다(reconcile 1건 최악 66초에서 106초). 기본값은 그대로 통과한다.
- 승인 reconciliation 은 잠금 10분을 유지하고 배치 수를 5에서 1로 줄였다(최악 2,000초에서 400초). 잠금을 늘리면 Pod 가 죽었을 때 확정이 그만큼 멈춘다.
- 검증: 환불 작업 큐 통합 테스트 5개와 시간 예산 시험 5개, 주입 4개(작업자 1개, SKIP LOCKED 제거, 승인 잠금 검증 제거, 옛 키 복원)가 각각 실패하는 것을 확인했다. 전체 1559 테스트 0 실패.

미충족과 범위 밖:
- 환불 작업자 수 2 는 실측하지 않았다. GKE 세션(P8 · P14 · P15)은 D-128 해결 뒤다.

## 2026-12-15 — 사가 소비 계측과 로컬 소비 비용 실측 (D-128 PR-A)

[PR284](https://github.com/Kimgyuilli/PeekCart/pull/284) · 계획 `D-128`.
D-124 에서 `order.created` 소비가 유입의 3분의 1 이하였던 원인을 가르기 위한 무료 단계다. 수정은 GKE 실측 뒤 고른다.

- 업무 리스너 22개에 groupId 와 같은 `id` 를 달아 리스너 타이머를 group 이름으로 읽게 했다. 두 러너(`d078-s3-run.sh` · `d129-run.sh`)가 리스너별 레코드당 시간과 파티션별 lag 원자료를 남긴다.
- D-124 lag export 재분석: 경합 run 은 product 예약 소비, 분산 run 은 order · payment 의 결과 소비도 밀렸다. payment 의 `order.created` 소비는 Pod 1개 · 스레드 1개라 모든 run 에서 밀렸다.
- 로컬 probe(단일 스레드): product 예약 레코드당 11.6ms(문장 11개, DB 서버 3.6ms), payment Payment 생성 7.9ms(문장 8개, 2.4ms). GKE 역산은 payment 약 13ms, product 약 50~60ms 라 product 만 크게 느리다.

미충족과 범위 밖:
- GKE 실측(P4)은 과금이라 사용자 승인 뒤에 한다. 수정(P5)과 재측정(P6)은 그 결과로 정한다. D-129 GKE 세션은 D-128 해결 뒤다.

## 2026-12-15 — 소비 속도 세션 판정 규칙과 원인 후보 수집 (D-128 P4 준비)

[PR285](https://github.com/Kimgyuilli/PeekCart/pull/285) · 계획 `D-128` §4.
과금 세션 규칙 3(판정 규칙은 세션 전에 고정)에 따라 P4 의 절차와 판정을 세션 전에 고정한 무료 단계다.

- 판정 규칙: R1(유입 끝 lag 이 유입 5초분 초과면 밀림), R2(리스너 처리 상한 대 초당 170건), R3(Pod 간 차이와 노드 · 스로틀 · PSI · 실패 · DB 시간), R4(레코드당 주기 분해와 로컬 대비 초과 성분). P5 선택표와 무효 · 중단 조건, 비용 상한 3시간을 함께 적었다. 계산은 `d128-judge.py` 가 한다.
- 원인 후보(MySQL CPU, fsync, Pod CPU, 재시도, 네트워크)마다 원자료를 대조해 빈칸을 하네스에 더했다. MySQL · Kafka CPU 와 PSI, 계정별 DB 서버 · 커밋 · 잠금 시간, redo · binlog sync, 파티션 → Pod 매핑, Service 까지의 왕복, 커밋 지연 시계열이다. lag 표본은 배수 끝까지 잇는다.
- D-124 export 재분석: 따라간 product Pod 가 run 마다 바뀌었고, spread 는 실패 3건인데도 두 파티션이 밀렸다. 노드 배치나 재시도 하나로는 설명되지 않아 contend · spread 를 3회씩 번갈아 돈다.

미충족과 범위 밖:
- P4 는 과금이라 사용자 승인 뒤에 한다. 확인 신호(계획서 §4.4 표)는 판정 출력과 export 를 사람이 대조한다.

## 2026-12-15 — CI Gradle 의존성 캐시를 job 별로 분리 (D-130)

[PR286](https://github.com/Kimgyuilli/PeekCart/pull/286) · 계획 `D-130`.
main CI 가 Maven Central 429 로 6회 연속 실패해 GHCR 이미지가 나오지 않았다. D-128 P4 세션의 선행 조건이다.

- 원인: test shard 7개와 guards 가 `setup-java` 의 gradle 캐시 키 하나를 함께 썼고, 키가 맞으면 다시 저장하지 않아 먼저 끝난 job 의 의존성만 남았다. `actions/cache` 로 job 별 키를 두고, 경로를 `setup-java` 와 같은 절대 경로로 맞춰 전환 전 항목을 이어받게 했다.
- Dockerfile 의존성 레이어는 `dependencies` 리포트라 jar 를 받지 않았다. `resolveDependencies` 로 jar 까지 받고 실패를 숨기지 않는다. 의존성 해석의 429 재시도는 6회 · 약 62초로 늘렸다(실측 확인).
- 이 PR 에서 처음 돈 flyway-contract 가 선행 결함 2건을 드러냈다. D-128 probe 의 skip(태그와 전용 태스크로 정규 test 에서 뺌), #283 이 옮긴 시험 2건의 기준선 이름(교체, 334건 유지).

미충족과 범위 밖:
- 캐시가 빈 이미지 빌드는 제한에 걸린 runner IP 에서 여전히 429 로 실패한다. CI 환경 문제라 실패 job 재실행으로 운영하고 D-130 을 부채로 열어 둔다(사용자 결정).


## 2026-12-15 — 재고 소진 정합성 run 과 판정 기준 (D-131)

[PR287](https://github.com/Kimgyuilli/PeekCart/pull/287) · 계획 `D-131`.
재고보다 주문이 많은 부하에서 판매 · 거절 정합성을 GKE 에서 잰 적이 없어(D-002c P10 은 계획만 있었다), D-128 P4 세션에서 측정 run 뒤
한 번 돌리기로 했다(사용자 결정). 판정 기준을 세션 전에 고정한 무료 단계다.

- 하네스: 초기화 · 검증 SQL 이 초기 재고를 변수로 받는다(기본 100,000 그대로). `d078-s3-run.sh` 의 `STOCK` 이 부하 전 재고를 정하고,
  결과가 다르면 부하 없이 멈춘다.
- 판정: 판매 수 = 초기 재고(K1), 음수 재고 0(K2), 나머지는 재고 부족 거절(K3). 건수 합계가 아니라 주문마다 product 원장과 order 상태를
  이어 분류한다. DLQ 로 빠진 주문은 5분 뒤 타임아웃 취소가 끼어 합계가 수집 시점에 따라 흔들리기 때문이다. DLQ 로 설명되는 주문은
  "거절 외 미결"로 따로 보고한다.

미충족과 범위 밖:
- P5(세션 run x1)는 과금이라 D-128 P4 세션에서 한다. 다품목 all-or-nothing 과 spread 재고 소진은 부하로 재지 않는다.

## 2026-12-15 — 측정 Pod 역할별 노드 배치와 lag 표본 수집 (D-128 P4 세션 중)

[PR288](https://github.com/Kimgyuilli/PeekCart/pull/288) · 계획 `D-128` §4.3 · §4.5 · §4.6 · §4.7.
P4 세션의 워밍업 3회가 모두 k6 부하 판정 무효였다. 측정 overlay 가 배치를 스케줄러에 맡겨 노드 하나에 mysql · kafka · order ·
payment · gateway · product 2개가 몰렸고 그 노드 CPU 가 3.83/4코어였다. 사용자 결정으로 세션을 유지한 채 배치를 저장소에 고정하고
그 SHA 로 다시 배포했다.

- `k8s/components/role-placement`: data(mysql · kafka · redis) · sync(gateway · user · order) · consumer(product · payment) 역할
  노드에 Deployment 를 고정한다. `gke-d078-contention` 이 쓰고 `gke-d129-payment` 는 물려받는다. 러너는 부하 전에 Pod 선택자와 노드
  라벨을 대조해 다르면 멈춘다(exit 7).
- lag 표본을 브로커 컨테이너 안에서 떠 표본 간격이 13~25초였다. 측정 격리 노드의 도구 Pod 에서 5초 고정 주기로 잰다(exit 6).
- 판정이 run 중에 처음 생긴 performance_schema 문장 종류를 모름으로 읽던 것을 0 에서 시작한 것으로 읽게 했다.

미충족과 범위 밖:
- D-129 의 pg-stub 역할은 그 세션 전에 D-129 §5 에서 정한다. `d129-run.sh` 의 lag 조회는 아직 브로커 안에서 돌아 D-129 세션 전에
  같은 방식으로 고친다.

## 2026-12-15 — 소비 속도 GKE 세션 기록과 재고 소진 run 결과 (D-128 P4 · D-131 P5)

[PR289](https://github.com/Kimgyuilli/PeekCart/pull/289) · 계획 `D-128` §4.9 · `D-131` §4.
D-128 P4 과금 세션(2026-12-15, main `c13c504e`, 역할 노드 3대, 클러스터 약 3시간 9분 · 약 $2.0~2.3 추정)의 기록이다.

- 측정 6회(contend 3 · spread 3)가 모두 유효였다. 병목 group 은 contend 에서 payment · product 의 `order.created`, spread 에서 업무
  group 4개 모두다. R2 는 모두 "리스너 시간이 상한", R3 는 모두 "차이 없음" 이다. product 주기는 contend 71.19ms(리스너 밖 90%, 재시도
  대기 확정), spread 20.92ms(커밋 83%, 확인 신호 43% 라 모순)다.
- D-131 x1 은 위반이 없었다(판매 1,000 = 초기 재고, 음수 재고 0, 재고 부족 거절 9,200). D-131 을 닫았다.
- k6 요약의 사용자 JWT 를 러너가 회수 직후 걷어내게 고쳤다. D-124 기록 7개 파일에 커밋돼 있던 토큰도 걷어냈다(`pruned.tsv`).
- order-service Hikari 풀이 w1 · c3 에서 찬 것을 D-132 로 등록했다.

미충족과 범위 밖:
- P5 는 고르지 않았다. §4.4 의 P5 표를 적용하면 멈출 곳이 둘이다(spread R4 모순, contend 재시도 대기가 R2 표에서 빠짐).
  사용자 결정 뒤에 고른다.
- 비용은 결제 콘솔 확인 전이다. AR · 시크릿 · GSA 는 다음 과금 세션까지 남겼다(사용자 결정).

## 2026-12-16 — 소비 속도 수정 선택과 재고 · 파티션 결정 (D-128 P5 선택)

[PR290](https://github.com/Kimgyuilli/PeekCart/pull/290) · 계획 `D-128` §5 · ADR-0051 · ADR-0052.
P4 결과에 §4.4 P5 표를 적용하고, 표가 멈추라는 곳을 사용자와 정했다(결정 6개).

- 재고: 조건부 원자 UPDATE 로 차감 · 반환하고 낙관락 재시도를 없앤다(ADR-0051). ADR-0048 게이트(contend DLQ/주문 중앙 0.15%)는
  미달(0.049%)이지만, 충돌 지연을 게이트에서 뺀 근거가 ADR-0049 뒤 뒤집혔다. 같은 상품 상한(커밋 시간, 추정 초당 120~170건)과 P6 의
  DB 비용 판정 · 되돌림 조건을 ADR 에 적었다. ADR-0025 는 Partially Superseded, ADR-0048 은 Superseded 다.
- 파티션 · 동시성: `order.created` 6파티션, product 2/Pod, payment `order.created` 6, 두 `stock.reservation.result` 3(ADR-0052).
  order 결과 소비는 `SET autocommit` 제거로 비용을 줄이는데, 트랜잭션 밖 DB 쓰기를 먼저 트랜잭션 안으로 옮겨야 한다.
- D-129 P14 의 before 이미지를 세션 main 에서 #282 · #283 을 되돌린 측정 전용 커밋으로 다시 정의했다.

미충족과 범위 밖:
- 구현은 PR-B2(재고) · PR-B3(트랜잭션 정리 · order autocommit) · D-132 · PR-B4(파티션 · 동시성 · 풀) · PR-D(P6 준비) 순서다.
- 결정 1 을 받을 때 "ADR-0025 게이트에 해당한다" 고 잘못 보고했고, ADR-0048 을 찾은 뒤 정정해 결정 6 을 다시 받았다(audit).

## 2026-12-16 — 재고 차감 · 반환의 조건부 원자 UPDATE (D-128 PR-B2)

[PR291](https://github.com/Kimgyuilli/PeekCart/pull/291) · 계획 `D-128` §5.5 · ADR-0051.

- 재고 쓰기를 JPQL 조건부 UPDATE 두 문장(차감 `stock >= :q`, 반환)으로 옮겼다. 선검사 SELECT 를 없앴고, 다품목은 productId
  오름차순으로 차감하며 중간 품목이 부족하면 같은 트랜잭션에서 되돌린 뒤 실패 원장과 `OUT_OF_STOCK` 을 남긴다. 반환 호출처 다섯은
  `restoreStock` 하나를 지난다.
- 두 쿼리의 `flushAutomatically` 는 승인 복구가 원장 엔티티를 바꾼 뒤 재고를 더하는 순서 때문에 필요하다. 빼면 clear 가 원장 해제를
  버려 재고가 두 번 더해진다. `updated_at` 은 엔티티가 채우던 값이라 UPDATE 가 함께 쓴다.
- 쓰는 곳이 없어진 `Inventory.decrease` · `restore` 와 `PRD-002` 를 지웠다. 충돌 전제 시험 셋을 "충돌 없이 정합" 시험으로 바꿨고,
  조건 · 정렬 · clear · flush · 되돌림 제거를 각각 주입해 시험이 실패하는 것을 봤다.
- 재시도 지표는 유지한다(ADR-0025 D2 · D3 은 재고 밖 일시 장애에 남는다). 재고 경로의 `optimistic_lock` 은 0 이어야 한다.

미충족과 범위 밖:
- 같은 상품 상한과 DB 비용은 P6 에서 잰다(ADR-0051 D7). `d128-judge.py` 의 "재시도 몫" 이름은 PR-D 에서 고친다.

## 2026-12-17 — order 커넥션 풀 autocommit 끄기와 트랜잭션 밖 쓰기 가드 (D-128 PR-B3)

[PR292](https://github.com/Kimgyuilli/PeekCart/pull/292) · 계획 `D-128` §5.6 · ADR-0052(Update Log).

- order-service 풀의 autocommit 을 끄고 `provider_disables_autocommit` 을 명시했다. 소비 트랜잭션 20회의 `SET autocommit` 이 40건에서
  0건이 됐고, Hibernate 는 첫 문장에서 커넥션을 잡는다.
- 전제 정정: "ShedLock · outbox poller · 정리 스케줄러 · 타임아웃 스케줄러의 트랜잭션 밖 쓰기" 는 없었다. ShedLock 6.3.1 은 자체
  `REQUIRES_NEW`, 나머지는 `@Transactional` 안이다. order 시험 448건 계측에서 autocommit 모드 운영 쓰기 0건. 트랜잭션 밖에서 쓰던 것은
  시험 fixture 8개 파일이었고 `FixtureJdbc`(호출마다 트랜잭션)로 바꿨다. 사용자에게 보고한 뒤 진행했다.
- `TransactionlessWriteGuard` 가 order 시험에서 커밋 없이 반납된 쓰기를 실패시킨다. 판정은 반납 시점이다(커밋 주체가 Spring · JPA 리소스
  로컬 · Flyway 로 여럿).
- ADR 인덱스 "관련 Layer 1 문서" 열이 실제 인용과 달라(0048 · 0050 · 0051 · 0052) 고쳤고, `consistency-hints.sh` 항목 4 로 자동 판정한다.

미충족과 범위 밖:
- order `stock.reservation.result` 비용 축소 효과는 P6 에서 잰다. 남은 순서는 D-132 · PR-B4 · PR-D · P6 이다.

## 2026-12-17 — order 동기 경로 문장 감축과 풀 예산의 동기 수요 항 (D-132, D-128 PR-C)

[PR293](https://github.com/Kimgyuilli/PeekCart/pull/293) · 계획 `D-132` · ADR-0052(D3 풀 예산).

- 원인(무료로 가름): 동기 경로(장바구니 추가, 주문 생성) 수요가 풀 10 의 61~69% 를 늘 쓴다. 요청당 점유는 커밋(서버 약 7.3ms)과 왕복
  약 10회로 정해지고, 약 29ms 를 넘으면 수요가 풀을 넘어 k6 고정 도착률 동안 대기열이 줄지 않는다. 트랜잭션 안 외부 호출은 없다.
- 장바구니 추가는 가격 캐시를 IN 질의 한 번으로, 장바구니 조회는 품목을 fetch join 으로 읽는다. 새 장바구니 6에서 5, 기존 6에서 4,
  주문 생성 8에서 7문장이고 `OrderRequestStatementCountIntegrationTest` 가 고정한다. 응답의 새 품목 id 는 `saveAndFlush` 로 채운다.
- 풀 예산의 동기 수요 항은 평시 11.6, 최악 18 이다(계획 §2.1). 풀 크기 설정은 D-128 PR-B4 가 한다.
- `d078-s3-run.sh` 가 부하 구간 시작 · 끝에 Pod cgroup CPU 를 뜬다.

미충족과 범위 밖:
- c3 점유 증가 가운데 약 6ms 는 원인을 가르지 못했다(후보 Pod 안 CPU 대기). P6 에서 부하 구간 PSI 로 가른다. P5 판정(order Hikari pending
  최대 0)은 D-128 P6 이다.

## 2026-12-17 — order.created 6파티션, 사가 소비 동시성, 커넥션 풀 예산 (D-128 PR-B4)

[PR294](https://github.com/Kimgyuilli/PeekCart/pull/294) · 계획 `D-128` §5.7 · ADR-0052(Update Log).

- `order.created` 를 6파티션으로 늘렸다. 배포 래퍼 · 토픽 가드 · E2E 사전 생성은 `OrderKafkaConfig` 선언을 정본으로 읽어 따라온다.
  KafkaAdmin 은 늘리기만 한다.
- 동시성: product `order.created` Pod 당 2, payment `order.created` 6, order · payment `stock.reservation.result` 3, 나머지 1.
- 풀(ADR-0052 D3): 리스너 스레드 합 + 스케줄 풀 + 작업자 + 커넥션 둘을 잡는 경로 + 동기 수요. order 31 · product 17 · payment 33 ·
  notification 11. 서비스 넷의 `ConnectionPoolBudgetIntegrationTest` 가 식과 동시성 값을 단언한다.
- 대조 실패와 결정: 풀에 overlay 의 최대 Pod 수와 롤링 몫을 곱하면 gke overlay 가 266 으로 기본 `max_connections` 151 을 넘었다. 사용자
  결정으로 300 을 명시했고 `test_connection_budget.py` 가 overlay 10개를 본다. 시험용 MySQL 은 연결 상한 1,200 으로 올렸다.

미충족과 범위 밖:
- 효과와 MySQL 메모리는 P6, payment 동기 수요 4 는 D-129 S0 에서 확인한다. D-129 되돌림은 문서 3개에서 충돌한다(이 PR 전 main 도 같음).
  코드만 되돌리면 충돌이 없어, PR-D 에서 §P14 의 before 커밋 정의를 고친다.

## 2026-12-17 — D-128 P6 절차 고정과 판정 · 하네스 준비 (D-128 PR-D)

[PR295](https://github.com/Kimgyuilli/PeekCart/pull/295) · 계획 `D-128` §5.8 · `D-129` §5.1 · §5.2 · §P14.

- 판정: 커밋(fsync) 확인 신호를 커밋 1회 서버 시간 기준으로 바꿨다. P4 spread 의 "모순" 은 레코드당 커밋(약 1.3회)과 단위가 달라서였다
  (결정 3). contend 와 spread 의 주기 차는 "경합 몫" 으로 이름을 바꿨다(ADR-0051 뒤 행 잠금 대기).
- P6 고정(D-129 §5.1): P8 뒤 S0 앞, before 이미지, w1 · w2 · s1 · c1 · x1. 통과는 spread run 의 모든 파티션 "따라감" 과 order Hikari
  대기 최대 0 이다. ADR-0051 D7 판정과 되돌림 조건, 비용(약 2.9시간, 약 $2.1~2.4, 상한 4시간)을 함께 적었다.
- 하네스: `d129-run.sh` 가 lag 을 도구 Pod 에서 재고, pg-stub 은 측정 격리 노드(monitoring)에 둔다. run 구간 export 에 서비스별 Hikari
  대기와 Pod 메모리를 더했다. D-129 §P14 의 before 커밋은 docs 를 뺀 코드만의 역패치다.

미충족과 범위 밖:
- D-128 P6 과 D-132 P5 는 과금 세션이다. 무료 단계는 이 PR 로 끝난다.

## 2026-12-18 — order autocommit 계약 시험의 새 연결 몫 분리 (D-128)

[PR296](https://github.com/Kimgyuilli/PeekCart/pull/296) · 계획 `D-128` §5.6 · audit 2026-12-18.

- PR-D 머지의 main CI 에서 PR-B3 계약 시험이 `SET autocommit` 4건으로 실패했다. 문장 요약은 서버 전체 집계인데, 새 연결은 초기화에서
  `SET autocommit` 을 두 번 보낸다(드라이버 1, Hikari 1). PR-B4 로 커진 고정 풀이 뒤에서 채워지며 구간에 섞였다. 시험 결함이다.
- 단언을 구간 안에 새로 열린 서버 연결 수의 두 배 이하로 바꾸고, 구간 전에 풀 채움과 연결 수 정지를 기다린다. 주입 결과는 §5.6 표와 같다.

미충족과 범위 밖:
- D-128 P6 은 과금 세션이다.

## 2026-12-18 — D-128 P6 GKE 세션 결과와 ADR-0051 되돌림 판정 방식 (D-128, D-129)

[PR298](https://github.com/Kimgyuilli/PeekCart/pull/298) · 계획 `D-128` §4.10 · `D-129` §5.1 · 기록 `loadtest/reports/2026-12-18/` · ADR-0053.

- D-129 세션 절차로 클러스터를 만들어 P8(하네스 관통 · 가드)을 통과하고 D-128 P6 을 돌았다. P6 은 통과하지 못했다. s1(spread)에서
  업무 group 4개가 모두 밀렸고, order Hikari 대기는 0 이었다. D-129 측정은 돌지 않았다. 가동 약 1.6시간.
- 부하 구간에서 MySQL 과 order Pod 가 CPU 한도(2코어)에 걸렸다. spread 의 Pod 주기는 P4 와 같은 수준인데 스레드 주기는 두 배라,
  product Pod 당 스레드를 둘로 늘려도 Pod 의 소비 속도가 늘지 않았다.
- 판정 스크립트가 동시성 2 의 Pod 에서 Pod 주기를 스레드 하나의 시간으로 읽던 결함을 고쳤다. P4 원자료의 수치는 바뀌지 않는다.
- ADR-0051 D7 의 되돌림 조건이 성립했으나 ADR-0052 와 섞인 비교라, 다음 P6 세션에서 조건부 UPDATE 유무를 같은 세션에서 비교해
  정한다(사용자 결정, ADR-0053).

미충족과 범위 밖:
- D-128 P6 실패 원인 분석(MySQL · order CPU 한도), 다음 P6 세션과 ADR-0053 비교 run 의 고정.
- D-129 P14 · P15 는 D-128 P6 통과 뒤다.


## 2026-12-18 — D-128 P7 주문당 CPU 분해와 용량 판정 (D-128)

[PR300](https://github.com/Kimgyuilli/PeekCart/pull/300) · 계획 `D-128` §6 · 기록 `loadtest/reports/2026-12-18/d128-cost-r{1..4}/`.

- 로컬 e2e 스택에서 주문 1건의 MySQL CPU 를 문장 범주별로 나눴다. 계정별 주문당 문장 수는 GKE s1 과 10% 안이다. 로컬 절대값은
  처리율에 따라 달라(초당 49건 14.55ms, 80건 10.04ms) 몫만 쓴다. 문장 CPU 68%, 문장 밖 32% 다.
- 10% 이상인 범주(커밋 · 멱등 기록 · order 업무)는 모두 사가가 요구하는 일이다. 낭비는 멱등 존재 확인 SELECT(약 5.5%)와
  payment · product 의 `SET autocommit`(약 4%)이다.
- 낭비를 걷어내도 MySQL 은 초당 170건에 2.65~2.86코어가 필요해 한도 2코어(ADR-0027)를 넘는다.

미충족과 범위 밖:
- MySQL · order 자원 조정(사용자 결정, 새 ADR 후보), 낭비 두 건의 수정 PR, 다음 P6 세션과 ADR-0053 비교 run 의 고정.

## 2026-12-19 — D-128 P8 멱등 기록 한 문장 (D-128)

[PR301](https://github.com/Kimgyuilli/PeekCart/pull/301) · 계획 `D-128` §7.1.

- 사용자 결정: P7 결과로 낭비 수정과 자원 ADR 을 함께 한다(계획 §7, P8~P10).
- `IdempotencyChecker` 는 존재 확인 SELECT 없이 `INSERT IGNORE` 의 바뀐 행 수로 새 이벤트를 판정한다. 소비마다 조회 한 건이 준다.
- 이전 구현은 동시 중복에서 호출자 커밋이 `UnexpectedRollbackException` 으로 실패했다(새 시험을 이전 구현에 돌려 확인). 이 수정으로
  함께 없어진다.

미충족과 범위 밖:
- P9 payment · product autocommit, P10 자원 ADR, P6 재측정.

## 2026-12-19 — D-128 P9 payment · product 풀 autocommit 끄기 (D-128, D-129)

[PR302](https://github.com/Kimgyuilli/PeekCart/pull/302) · 계획 `D-128` §7.2 · `D-129` §P14.

- payment · product 풀의 autocommit 을 끄고 `provider_disables_autocommit` 을 켰다. 소비 트랜잭션의 `SET autocommit` 이 0 이 된다.
- 트랜잭션 밖 쓰기 가드와 `FixtureJdbc` 를 공통 testFixtures 로 옮겼다. 가드는 풀 autocommit 을 끈 서비스에서만 켜진다. 두 서비스
  시험 전체에서 가드가 기록한 쓰기는 모두 시험 fixture 였고 운영 코드는 0건이다.
- D-129 P14 before 역패치는 시험 파일도 빼고 운영 코드만 되돌린다(사용자 결정). P9 가 dispatch 시험 fixture 를 고쳐 문서만 뺀
  역패치가 적용되지 않았다.

미충족과 범위 밖:
- P10 자원 ADR, P6 재측정.

## 2026-12-19 — D-128 P10 측정 환경 자원 (D-128, D-129)

[PR303](https://github.com/Kimgyuilli/PeekCart/pull/303) · 계획 `D-128` §7.3 · ADR-0054.

- P8 · P9 뒤 로컬 재측정(r5 · r6)에서 주문당 문장 수는 42.5 에서 32.0 으로, MySQL net CPU 는 약 9% 줄었다. 초당 170건에는 여전히
  2.66~2.87코어가 필요하다.
- ADR-0054(사용자 선택): 측정 overlay 에서 MySQL 을 전용 `db` 노드에 두고(상한 3500m, 요청 3000m), order 를 둘로 늘린다. base 와
  운영 overlay 는 ADR-0027 그대로다.
- 러너가 gateway · user 의 CPU 를 뜨고, judge 가 노드별 부하 구간 CPU 합을 낸다. D-129 §5 세션은 역할 노드 4대이고 예상 비용을
  다시 계산했다.

미충족과 범위 밖:
- P6 재측정과 ADR-0054 D4 확인(과금 세션, 승인 필요).

## 2026-12-19 — D-128 P6 통과와 D-129 GKE 측정 (D-128, D-129, D-132)

[PR308](https://github.com/Kimgyuilli/PeekCart/pull/308) · 계획 `D-128` §4.12 · `D-129` P14 · 증적 `evidence/d129-payment-gke-2026-12-19.md`.

- 같은 날 첫 세션은 order 둘이 gateway 와 sync 노드를 포화시켜 실패했다(§4.11, [PR306](https://github.com/Kimgyuilli/PeekCart/pull/306)).
  order 를 하나로 되돌리고([PR307](https://github.com/Kimgyuilli/PeekCart/pull/307)) 다시 돌아 P6 이 통과했다. D-128 · D-132 완료.
- ADR-0053 비교에서 ADR-0051 의 MySQL 비용이 경계 안이라 ADR-0051 을 유지한다.
- D-129: 작업 큐 뒤 READY backlog 최대가 약 40분의 1, 승인 지연 중앙값이 66초에서 1.2초로 줄었다. 불변식은 모든 run 에서 지켜졌다.

미충족과 범위 밖:
- D-129 R4(after + Pod 삭제) 3회가 k6 부하 판정 무효다. 원인 확인이 남았다.
- CI 워크플로와 main 필수 체크는 사용자 지시로 꺼져 있다.

## 2026-12-19 — D-129 R1 · R4 재측정과 완료 (D-129)

[PR309](https://github.com/Kimgyuilli/PeekCart/pull/309) · [PR310](https://github.com/Kimgyuilli/PeekCart/pull/310) · 증적 `evidence/d129-payment-gke-2026-12-19.md`.

- 2026-12-19b 의 R4 무효는 러너가 Pod 삭제를 k6 setup 중에 한 결함이었다. k6 setup 끝(`LOAD_START`)부터 세게 고쳤다.
- 부하 중 크래시로 다시 돈 R1 · R4 세 run 은 모두 불변식을 지켰고 PG 호출 전 중단 0건이다. after 는 크래시 중에도 승인 지연
  중앙값 1.3~1.5초다.
- Pod 삭제 run 은 replica 1개에서 결제 준비 거절이 의도된 결과라 k6 부하 판정 대신 불변식으로 판정한다(D-129 §4.5 정정).

미충족과 범위 밖:
- CI 워크플로와 main 필수 체크는 사용자 지시로 꺼져 있다.
