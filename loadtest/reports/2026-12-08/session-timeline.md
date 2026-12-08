# D-124 GKE 세션 시각 기록 (UTC, 날짜 2026-12-08)

계획 `docs/plans/D-124.md`. 세션 main `2b59b8b5a76b68c1b10ce3da54ebc9e3f21d5686`(#277), main CI 48057225980 성공.
기록 브랜치 `docs/d124-gke-session`.

| 시각 | 단계 | 내용 |
|---|---|---|
| ~12:46 | S0-1 | 계획 §2 전제를 세션 SHA 에서 다시 대조. 계획 기준 `6eb69392` 이후 docs·loadtest 밖 변경 0(#277 은 하네스와 문서뿐) |
| ~12:46 | S0-2 | gcloud configuration `peekcart-d078` 활성화. `billingEnabled: False` 확인. GSA 는 compute 기본 SA 만, 시크릿 조회는 결제 미연결로 거부 |
| ~12:50 | S0-2 | 사용자가 결제 계정 연결(`billingEnabled: true`) |
| 12:53:15~12:54:40 | S0-2 | `compute.googleapis.com` 이 꺼져 있어 다시 켰다(10-25 에는 켜져 있었다). 세션 API 7개 켜짐 확인 |
| 12:54:50~12:55:0x | S0-3 | 서명키 시크릿 2개 재생성(`peekcart-gateway-internal-signing-key` ← `local-keys/dev-gateway-internal-private.pem`, `peekcart-user-jwt-signing-key` ← `dev-jwt-private.pem`, 버전 1), GSA `peekcart-gateway-signer`·`peekcart-user-signer` 재생성, 각자 자기 시크릿에만 `secretAccessor`. 업로드한 키의 공개키 SPKI SHA-256 앞 16자 `908f1da22b4db672`·`17df680623f50fe6` = local-keys = 커밋된 ConfigMap. 노드 SA `roles/artifactregistry.reader` 는 프로젝트에 남아 있음 |
| 12:55:39~12:57:33 | S0-4 | AR 리포지토리 `peekcart` 재생성, 태그 `2b59b8b5…` 6개 승격(재시도 없음, `s0-promote.txt`). AR digest 6개 = GHCR digest. `session-scripts/session-pin.sh` 로 치환 7개 파일(커밋하지 않음). 세션 overlay 3개(`gke-d002a-mysql-2000m`·`gke-d002a-mysql-500m`·`gke-d078-contention`) 렌더에서 자리표시 0, GHCR 참조 0, 앱 이미지 전부 digest |
| 12:58:58~13:03:45 | S1-1 | GKE `peekcart-d078` 생성. **1.35.8-gke.1796003**(지난 세션 1.35.6-gke.1250001 과 다르다), STABLE, `ADVANCED_DATAPATH`, WI `peekcart-d078.svc.id.goog`, 관리형 Secret Manager 애드온 없음, `e2-standard-4` × 2, `pd-balanced` 50GB. 명령은 `s1-cluster.txt` |
| 12:59:11 | S1-3 | loadgen 첫 생성 실패: default 서브넷이 클러스터 생성 중이라 `not ready`. 클러스터 뒤 재시도 |
| 13:03:17 | S0-3 | 사용자 결정: Slack webhook 은 실제 값을 다시 등록한다(Slack 앱 webhook 은 살아 있고 Secret Manager 사본만 10-25 S5 에서 지웠다). 시크릿 `peekcart-slack-user-webhook`·`peekcart-slack-ops-webhook` 을 버전 없이 생성, 값은 사용자가 클립보드 파이프로 넣는다 |
| 13:04:1x~13:04:19 | S1-3 | loadgen `peekcart-d078-loadgen` 생성(10.178.0.5, `e2-medium`, debian-12) |
| 13:04:30~13:04:37 | S1-1 | WI 바인딩 2개(`[peekcart/gateway]`·`[peekcart/user-service]`, `roles/iam.workloadIdentityUser`). GSA 를 지웠다 다시 만들어 새로 부여했다(`s1-wi.txt`) |
| 13:04:54~13:05:06 | S1-1 | CSI chart 1.6.1(`syncSecret.enabled=false`, audience `peekcart-d078.svc.id.goog`), provider-gcp v1.17.0(플러그인 이미지 digest 고정 매니페스트). driver DS 3(monitoring 노드 포함), provider DS 2 |
| 13:0x~13:05:09 | S1-1 | `monitoring-pool`(`e2-standard-2` × 1, 라벨 `peekcart.io/role=monitoring`, `NoSchedule` taint) Ready. cleanup dry-run 은 클러스터·loadgen 만 가리킴 |
| 13:05:2x~13:05:57 | S1-3 | loadgen k6 v2.2.0(commit 00a9a1b7f5, 지난 세션과 같다). 스크립트 2개·`users.csv`(451줄) sha256 로컬과 같음 |
| ~13:06 | S1-2 | `monitoring` namespace 를 먼저 만들었다(사용자의 `grafana-ops-webhook` 생성 대기) |
| ~13:08 | S0-3 | 사용자가 넣은 버전 1 두 개는 Slack webhook 이 아니라 채널 링크(`https://<워크스페이스>.slack.com/archives/<채널>`, 51자)였다. 형식 검사(`hooks.slack.com/services/` 접두사 0)에서 걸러 `grafana-ops-webhook` 생성 전에 멈췄다 |
| 13:09~13:13 | S0-3 | 사용자 지시("브라우저에서 직접")로 Claude 가 Slack 앱 `PeekCart Alerts` Incoming Webhooks 화면의 Copy 버튼을 눌러 클립보드 → `gcloud secrets versions add` 로 넣었다. 값은 출력하지 않고 채널명·형식·해시 앞 16자만 봤다. 페이지 해시 = 클립보드 해시 = 정본 버전 2: `#peekcart-test-user` `4a013f43c57c122d`, `#peekcart-test-ops` `81a6b4727721c1ae`(둘 다 2026-10-22 등록 원본, 81자). 버전 1 두 개는 disable, 클립보드는 비웠다 |
| 13:13:04 | S1-2 | `grafana-ops-webhook`(키 `url`) 생성. 해시 앞 16자 = 운영 정본 `81a6b4727721c1ae` |
| 13:13:12~13:14:47 | S1-2 | `kube-prometheus-stack` 91.4.0(`--wait`), Grafana 13.2.1. Grafana·Prometheus·operator·kube-state-metrics 는 `monitoring-pool`. Grafana env `PEAKCART_OPS_SLACK_WEBHOOK_URL` ← `grafana-ops-webhook/url`. shared 적용(대시보드 4개 `peekcart-*`, 알림 규칙 16개) |
| ~13:15 | S1-2 | port-forward 3000·9090. 로컬 `[::1]:3000` 에 gyuill-portfolio vite 개발 서버가 떠 있어 `localhost:3000` 이 Grafana 대신 vite 로 갔다(Python·curl 모두). 세션 스크립트가 `localhost:3000` 을 쓰므로 사용자 결정으로 vite 를 종료했다. 이후 `localhost:3000` = Grafana, `admin:admin` 200 |
| 13:15:50~13:20:00 | R 배포 | `deploy-overlay.sh k8s/overlays/gke-d002a-mysql-2000m`(digest 치환본, preflight skip 사유 "읽기 스택") exit 0. kafka 선행, 토픽 30개 생성·파티션 수 일치(`r-deploy.txt`) |
| 13:20:00~13:21:26 | R §3.3 | 콜드 기동: product-service 재시작 3회, 모두 exit 1(Flyway `Communications link failure` ← `Connection refused`, MySQL 기동 전). startupProbe 실패 이벤트 9회는 기동 중 포트 미개방이고 Killing 이벤트 0 → **startupProbe 로 인한 kill 없음**. mysql·redis·kafka 재시작 0(`r-cold-start.txt`) |
| 13:21:43~13:21:44 | R 시드 | `d002a-product-seed.sql` → 카테고리 1·상품 100·재고 100(`r-seed.txt`). 측정 LB `10.178.0.8`, Prometheus target product-service up. `@@performance_schema` 1, `peekcart_product` SELECT 누계 읽힘 |
| 13:22:01~13:34:18 | R2 | `BLOCK=r2 MYSQL=2000m LABEL=L1 BULKHEAD=1 CELLS="detail:on list:on" REPS=4` exit 0, 8 run 모두 셀 상한 대조 통과(`db_max_concurrency` 1, MySQL limit 2). 첫 실제 run 에서 하네스 P2 값(D-109 지표 3개 전후, product SELECT 누계, Pod uid 전후)이 모두 찍힘. 셀 r1 은 사전 규칙대로 `r-runs/warmup/` 으로 옮김 |
| ~13:35 | R2 판정 | 측정 run(r2~r4). detail ON 503 0.182·0.120·0.144% → **중앙값 0.144% < 0.5%**, §3.1 대로 "soft 갱신(D3)이 GKE 에서 만료 겹침 503 을 없앴다"(기준선 10-25 5.9%). `cache_refresh_rejected_total` 0·0·0, `cache_stale_served_total` 0, `cache_load_coalesced_total` 34,506·37,038·29,691. 200 rps 중앙 detail 4,052.5(산포 1.1%)·list 3,477.3(1.7%), p95 134.7·181.2ms, list 503 0. product SELECT 차분 detail 1,035~1,064·list 202~205. MySQL 코어(meta 스냅샷 차분 ÷ 60초) detail 0.062~0.070·list 0.040~0.042, MySQL 스로틀 0. product 2.86~2.94코어(한도 3)·스로틀 3.7~6.4초 |
| 13:34:31~13:43:04 | R3 | `BLOCK=r3 … OUTAGE=1 CELLS="detail:on list:on" REPS=2` exit 0. 4 run 모두 워밍업 → Redis 0 replica → k6 → trap 복구(`redis_restored ok`), 블록 끝 Redis 1/1 |
| ~13:44 | R3 판정 | SELECT 차분 detail 245·247, list 211·214. 규칙 산식(− R2 같은 EP 측정 run 중앙값 detail 1,039·list 204): detail −794·−792 → ≤ 1,560 → **"장애 중 DB 조회가 키 수에 묶였다"**. list 7·10 → ≤ 10 → **"Pod 사본으로 응답했다"**(r2 는 경계값). **산식 결함**: R2 detail 의 SELECT 차분은 배경 조회가 아니라 정상 재고 갱신 로딩을 포함해 detail 로딩 수가 음수가 됐다. 원값 245·247 을 상한으로 봐도 1,560 이하라 판정은 같다. 판정 없이 적는 값: 503 0·0·0·0%, `cache_stale_served_total` 23,139·23,266(detail)·23,497·23,687(list), `cache_refresh_rejected_total` 0 |
| ~13:44 | R3 관찰(계획 밖) | 장애 중 처리량: detail 200 rps 192.2(p95 2,334ms), list 387.5(p95 1,261ms). 정상(R2) 대비 4.7%·11.1%. 요청마다 Redis 연결 시도(connect-timeout 300ms) 뒤 사본으로 넘어가는 비용으로 추정(미확인). MySQL 코어 0.035~0.045 |
| 13:43:46~13:50:18 | R4 | `BLOCK=r4 MYSQL=500m LABEL=M5 BULKHEAD=1 CELLS="list:on" REPS=4` exit 0. 블록 준비가 MySQL limit 500m 적용·대조(새 Pod `mysql-6646d6948b-lwrrh`). r1 은 `warmup/` |
| ~13:51 | R4 판정 | list ON 200 rps 중앙 3,566.9(산포 0.7%, p95 166.8ms, 503 0) = R2 list ON 3,477.3 의 +2.6%(±10% 안). MySQL 스로틀 차분 0·0·0초(< 1초), MySQL 0.038~0.042코어. 두 예측 모두 맞음 → **"캐시 hit 목록은 MySQL CPU 상한에 반응하지 않는다(블로그 28편 354행 현상 없음)"**. A2 는 돌지 않는다 |
| ~13:52 | R export | `session-scripts/r-export.sh`: 측정 run 13개(R2 6·R3 4·R4 3) × d078-1·2·4, R2 detail r3 의 d078-jvm. `grafana/` 106개, 전부 시계열 있음. PNG 캡처는 Prometheus 에 남은 데이터로 W 대기 중에 찍는다 |
| 13:51:05~13:52:01 | R 정리 | `kubectl delete ns peekcart`(`r-ns-delete.txt`), peekcart PV 회수. R 블록 전체 13:22~13:50 |
| 13:52:09~13:5x | W 배포 | `deploy-overlay.sh k8s/overlays/gke-d078-contention`(C0, `GW_URL` 없이) exit 0. kafka 선행, 토픽 30개 생성·파티션 수 일치(`w-deploy.txt`) |
| 13:56:02~13:57:53 | W 배포 | payment Secret 에 Toss smoke 값, payment 재기동, 전체 rollout |
| 13:58:02 | W §3.3 | 콜드 기동(`w-first-deploy.txt`): order 1·payment 1·user 2·product 1·1·3 재시작, 모두 exit 1. 원인 `Connection refused`(MySQL 기동 전), product 1개는 마지막이 `Table definition has changed`(replica 3개 동시 기동 중 마이그레이션 경합으로 추정). **startupProbe 로 인한 kill 0**(10-26 의 exit 143 재현 없음). Killing 1건은 Toss 재기동으로 교체된 이전 payment Pod. D-114: `/var/lib/kafka/data` `root:appuser` setgid(`drwxrwsr-x`), `logs` `appuser:appuser`. D-122: kafka-pvc 10Gi, `df` 10,218,772KiB(계획 "약 10,283,868" 대비 −0.6%), mysql-pvc 10Gi. `@@performance_schema` 1 |
| 13:58:26~13:58:3x | S3-2 | 사용자 시드 451(450 + admin). gateway port-forward 18080. 인증 왕복 게이트 PASS. `users.csv` 재생성 결과가 기존과 같음(sha256) |
| 13:58:36~14:01:15 | S3-2 | 상품 1,000개, 가격 캐시 1000/1000, `PRODUCT_IDS` 1,000개(3,893바이트) → loadgen `/tmp/product-ids.txt`(1,000개 확인). 429 프로브 PASS(429 9,745건). gateway LB `10.178.0.9` |
| 14:01:49~14:02:17 | S3-3 | 토픽 상태 가드 exit 0(토픽 30개 파티션·config 일치, 업무 group 22개 전 파티션 할당) |
| 14:02~14:07:29 | S3 C0 | 워밍업 w1(contend, USERS 450·RPS 170·60s, `J4=1 J4_DELAY=125`). k6 exit 99 무효, 수락 5,440, 드롭 4,761. 배수 outbox 0 까지 16초(10-26 w1 94초)·lag 0 까지 108초. DLQ order 0·product 4(`exception_type` 은 래퍼 `ListenerExecutionFailedException` 4), 음수 재고 0, 재시작 run 전후 같음. J4 원자료 4시점(`w1-j4.tsv`)·Pod uid 동일·performance_schema 값 읽힘, `d124-j4.py` 계산 동작(워밍업이라 값은 쓰지 않음) |
| 14:0x~14:1x | 캡처 | `session-scripts/grafana-auth-proxy.py`(3001 → 3000, Basic 인증 헤더)로 R 블록 캡처 25장(`grafana/capture-plan-r.tsv`, `capture-r.txt` exit 0). 10-26 세션의 프록시는 저장소에 없어 새로 만들었다 |
| 14:07:56~14:13:23 | S3 C0 | 워밍업 w2. k6 exit 0 **부하 판정 유효**(드롭 29 ≤ 102), 수락 10,172. 워밍업 판정 미수렴(w1 대비 +87.0%). 배수 outbox 9초·lag 136초. DLQ product 5(`exception_type` 은 전부 래퍼 `ListenerExecutionFailedException`) |
| ~14:15 | 하네스 편차 | `exception_type` 이 래퍼만 남아 §3.2 D-078 ⑤ 의 "사유별 건수" 를 가르지 못한다(첫 실제 run 에서 발견). 측정 run 전에 `d078-s3-run.sh` counts 에 `exception_message`(숫자 → `#`, 앞 300자) 별 건수 두 줄을 더했다. 기록만 더하는 변경이고 측정 조건은 같다. 실행 중 스크립트 수정을 피하려고 w2 가 끝난 뒤 고쳤다(`bash -n`·샘플 SQL 확인) |
| 14:13:57~14:19:12 | S3 C0 | 워밍업 w3. k6 exit 0 유효(드롭 0), 수락 10,201, **워밍업 판정 수렴**(w2 대비 +0.3%), order·product 재시작 run 전후 같음 → 워밍업 끝. 배수 outbox 35초·lag 127초. DLQ product 3, `exception_message` 별: 3건 모두 `StockReservationConsumer.handleOrderCreated` 의 "Row was updated or deleted by another transaction … Inventory"(낙관락). D-108 §3.2 의 MySQL 표본(`d078-mysql-sampler.sh`)은 C0·C1·C2 대조용이라 D-124 §3.2(대조 생략)에 따라 돌지 않는다 |
| 14:19:26~14:24:52 | S3 C0 | **측정 c1(판정 run) 유효 → C0 통과**. 수락 10,201, 드롭 0. 배수 outbox 99초·lag 139초. DLQ order 0·product 8(전부 낙관락 "Row was updated or deleted by another transaction"), 예약 RESERVED 10,193 + DLQ 8 = 주문 10,201, 음수 재고 0, 재시작 run 전후 같음. J4(c1 단독): 점유비 1.648, 비율 0.433(혼합), 부하 중 발행비 0.998 |
| 14:25:05~14:30:38 | S3 C0 | 측정 c2(contend) 유효. 수락 10,201, 드롭 0. 배수 outbox 13초·lag 145초. DLQ order 0·product 4(전부 낙관락), RESERVED 10,197 + DLQ 4 = 10,201, 음수 재고 0 |
| 14:30:49~14:36:11 | S3 C0 | 측정 c3(contend) 유효. 수락 10,201, 드롭 0. 배수 outbox 12초·lag 134초. DLQ order 0·product 4(전부 낙관락), RESERVED 10,197 + DLQ 4 = 10,201, 음수 재고 0, 재시작 변화 없음. contend 측정 3개 모두 유효(재시도 미사용) |
| ~14:37 | J4·D-119 판정 | `d124-j4.py s3/c0`: 유효 contend 3개 모두 J4 유효. 점유비 1.648·1.620·1.625 → 중앙 1.625 > 1.2 이라 D-110 식. 비율 0.433·0.501·0.479 → **중앙 0.479, 0.3~0.7 사이 → "혼합"**. 부하 중 발행비 0.998·0.989·0.986 → **중앙 0.989 ≥ 0.9 → "발행이 수신을 따라간다"**(로컬 K1 0.986 과 같은 경계) |
| 14:36:26~14:42:36 | S3 C0 | **측정 s1(spread) 유효**. 수락 10,200, 드롭 0. 배수 outbox 18초·lag 184초. DLQ 0, RESERVED 10,200, 음수 재고 0, 재시작 변화 없음. 측정 블록 4 run 모두 유효(재시도 미사용) |
| ~14:43 | S3 집계 | 지연(`latency-summary.txt`): order outbox 대기 p99 c1 1,098·c2 930·c3 959·s1 1,079ms, product outbox p99 567~675ms, 사가 왕복 p50/p99 c1 55.4/131.1s·c2 76.3/138.1s·c3 90.3/134.0s·s1 66.7/146.8s. 만료 취소 0(전 run 주문 상태 PENDING 만). DLQ/주문 c1 0.078%·c2 0.039%·c3 0.039%(중앙 0.039%, ADR-0048 게이트 0.15%), 사유는 전부 낙관락(`exception_message`). Kafka run 당 +15~16MiB(측정 c1~c3·s1), MySQL +98~115MiB. 재시작: 측정 run 전후 변화 0(liveness kill 0) |
| ~14:44 | 판정 | D-122 유입 항목(주문당 레코드 5개 × 1KiB)으로 10,201건이면 약 50MiB, 실측 15MiB 와 3.3배 차이 → §3.2 대로 **재산정 미해결**. 측정 overlay 는 5개 중 2개(`order.created`·`stock.reservation.result`)만 만들어 실제 레코드 수 기준이면 약 20MiB(1.3배 안)라는 사정을 함께 적는다 |
| 14:4x | 마무리 | c3·s1 export(`s3-export-c3s1.txt`, exit 1 은 마지막 줄 `[ run = JVM_RUN ]` 거짓의 상태값이고 실패 0). c1·c2 export(`s3-export-c1c2.txt`). W 캡처 계획 34장(`grafana/capture-plan-w.tsv`). 환경 지문(`environment-fingerprint.txt`) |
| 14:4x | 캡처 | W 캡처 34장(c1~c3·s1 의 `d078-5`·`d078-5-drain`·`d078-6`, c2 의 `d078-jvm`, `grafana/capture-w.txt` exit 0). R 25장과 합쳐 59장 |
| 14:44:xx~14:45:10 | S5 | `kubectl delete ns peekcart`(`s5-ns-delete.txt`). port-forward 3개·인증 프록시 종료 |
| 14:45:1x~14:50:28 | S5 | `cleanup.sh`(`cleanup.txt`): 클러스터·loadgen 삭제, 7종 모두 `[0]` |
| 14:50:36~14:51:xx | S5 | AR 리포지토리 `peekcart`·Secret Manager 시크릿 4개·GSA 2개 삭제(D-124 §5 S5, 잡힌 다음 과금 세션 없음), 재조회 각 0(`s5-delete.txt`, 첫 조회의 GSA 1 은 반영 지연). 세션 치환 7개 파일 `git restore`. gcloud configuration `default` 로 원복 |
| ~14:5x | S5 | 사용자가 결제 연결 해제(`billingEnabled: false`). 클러스터 가동 12:58:58~14:50:28Z 약 1시간 52분, 계획 §7 단가(시간당 약 $0.53~0.63)로 약 $1.0~1.2 추정(결제 콘솔 확인 전) |
