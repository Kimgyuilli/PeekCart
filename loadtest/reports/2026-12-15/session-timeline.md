# D-128 P4 세션 timeline (2026-12-15)

계획: `docs/plans/D-128.md` §4 · `docs/plans/D-131.md` §3. 세션 main `d6678359`(#287), main CI 49550326126 성공(첫 시도,
재실행 없음). 배치 고정 PR #288 머지 뒤 재배포했고 측정 run 은 모두 `c13c504e` 에서 돌았다(15:33 행). 결과는 D-128 §4.9 ·
D-131 §4 다. 아래 S0 앞부분은 직전 후보 `cdf3f430`(#286, CI 49540347742 성공)에서 대조했다.

## S0 (클러스터 없음)

- §4.1 전제 재대조(`cdf3f430`): `ef6c2dd0..cdf3f430` 에 `src/main` 변경 0, `k8s/` 변경은 `kafka-lag-dashboard.json`(#285 커밋 지연
  패널)뿐이다. `gke-d078-contention` 렌더는 D-124 세션 `2b59b8b` 와 같다. payment dispatch 설정은 그대로다(작업자 4 · 1초, 환불 2 ·
  30초). §4.1 #3 의 근거 줄은 `ProductKafkaConfig.java:141` 이 아니라 150행(`new JitteredSequenceBackOff(0.5, 1_000, 5_000, 30_000)`)
  이다. 값은 같고 줄 번호만 틀렸다.
- GHCR 이미지 6개(태그 `cdf3f43061e5d601eb5fd4e96bf4a89683aae96f`): gateway `4293290ef518`, user `62ffb65894db`, product
  `557996aba090`, order `0d59f7793e78`, payment `60726241b3fc`, notification `2db7377e7752`(전체는 `session-scripts/session-pin.sh`).
- GCP 상태: `billingEnabled: False`. API 9개(container · compute · artifactregistry · secretmanager · iam · iamcredentials ·
  billingbudgets 등)는 켜져 있다. GSA 는 기본 compute SA 뿐이다(D-124 S5 에서 2개 삭제). 시크릿 · AR 조회는 `BILLING_DISABLED`.
- 서명 키 fingerprint(SPKI SHA-256 앞 16자): local-keys 와 커밋된 ConfigMap 이 `908f1da22b4db672` · `17df680623f50fe6` 로 같다.
- 범위 추가(사용자 결정): 재고 소진 정합성 run(D-131)을 이 세션의 측정 run 뒤에 붙인다. 판정 기준을 세션 전에 고정하려고
  PR #287 을 먼저 머지한다. 그 머지 SHA 가 세션 main 이 되므로 위 이미지 digest 는 새 SHA 로 다시 받는다.
- 결제 연결은 사용자가 직접 했다(`billingEnabled: true`). 예산 알림 "₩20,000 월 예산 알림" 50 · 90 · 100 · 150% 그대로다.
- 시크릿: 서명 키 2개를 local-keys 에서 올렸다(버전 1). 업로드 뒤 SPKI 앞 16자가 `908f1da22b4db672` · `17df680623f50fe6` 로 같다.
  Slack 시크릿 2개(`peekcart-slack-user-webhook` · `peekcart-slack-ops-webhook`)는 값 없이 만들었고 값은 사용자가 넣는다.
- GSA `peekcart-gateway-signer` · `peekcart-user-signer` 를 만들고 각자 자기 서명 키 시크릿에만 `secretAccessor` 를 줬다(교차 없음
  확인). WI 바인딩은 S1 에서 클러스터 뒤에 건다.
- AR 리포지토리 `peekcart`(asia-northeast3, docker)를 다시 만들었다.
- 세션 main `d6678359`: `cdf3f430` 이후 변경은 문서와 loadtest 하네스 · SQL 뿐이다(`k8s/` · `src/main` 변경 0). §4.1 대조 결과는 같다.
  이미지 6개의 digest 가 `cdf3f430` 과 같다(코드 무변경, 재현 빌드).
- 승격: `scripts/promote-images.sh --project peekcart-d078 --tag d6678359ac79…` 로 6개를 AR 에 올렸다. GHCR · AR · `session-pin.sh` 의
  digest 가 6개 모두 같다. 치환(커밋하지 않음)은 7개 파일이고 `gke-d078-contention` 렌더에서 자리표시 0, 앱 이미지 5개 전부 AR digest
  다(kafka `3.8.1` · mysql `8.0.46` · redis `7.2` 는 태그).
- Slack webhook: W 와 D-129 구성 모두 notification-service 가 없고 Slack 참조가 0이다. Grafana 의 운영 webhook 참조는 `optional: true`
  다. 두 값 모두 이 세션의 배포와 판정에 쓰이지 않는다. 넣을지는 사용자가 정한다.
- 로컬 포트: 3000 을 다른 프로젝트(`gyuill-portfolio`)의 vite 개발 서버가 쓰고 있다. 3001 · 9090 은 비어 있다.

## S1 (과금 시작, 사용자 승인 뒤)

| 시각(UTC) | 단계 | 내용 |
|---|---|---|
| 13:41:44~13:46:47 | S1-1 | GKE `peekcart-d078` 생성(`s1-cluster.txt`). **1.35.9-gke.1673001**(D-124 는 1.35.8-gke.1796003), STABLE, `e2-standard-4` × 2, `pd-balanced` 50GB, WI, Dataplane V2. kubeconfig 는 `.cache/kube/peekcart.yaml` 에만 생겼고 기본 kubeconfig 의 context(다른 프로젝트)는 그대로다 |
| 13:46:5x~13:47:49 | S1-1 · S1-3 | `monitoring-pool`(`e2-standard-2` × 1, 라벨 · `NoSchedule` taint)과 loadgen `peekcart-d078-loadgen`(10.178.0.13, `e2-medium`, debian-12)을 같이 만들었다. 클러스터 뒤라 서브넷 not ready 는 없었다 |
| ~13:48 | S1-1 | cleanup dry-run 은 클러스터 · loadgen 만 가리킨다(미부착 디스크 · 예약 IP 없음, `s1-cleanup-dryrun.txt`). 노드 SA `roles/artifactregistry.reader` 는 프로젝트에 남아 있다. WI 바인딩 2개(`[peekcart/gateway]` · `[peekcart/user-service]`)를 새 GSA 에 걸었다(`s1-wi.txt`) |
| 13:48:2x~13:48:46 | S1-1 | CSI chart 1.6.1(`syncSecret.enabled=false`, audience `peekcart-d078.svc.id.goog`), provider-gcp v1.17.0. driver DS 3, provider DS 2(`s1-csi.txt`) |
| 13:49:01~13:49:06 | S1-3 | k6 v2.2.0(commit `00a9a1b7f5`, D-124 와 같다)을 GitHub 릴리스 tarball 로 설치(sha256 `b5a8003c86f3…`). 이전 세션은 설치 방법을 남기지 않아 이번에 적는다. `d002bc-contention.js` · `d002bc-ratelimit-probe.js` · `users.csv`(451줄) sha256 로컬 = 원격, contention 은 D-124 와 같다 |
| 13:48:5x~ | S1-2 | 운영 경보 webhook 은 넣지 않기로 했다(사용자 결정). `grafana-ops-webhook` 없이 kube-prometheus-stack 91.4.0 설치(Grafana 참조는 `optional: true`) |
| 13:49:00~13:50:27 | S1-2 | kube-prometheus-stack 91.4.0(`--wait`), Grafana 13.2.1. Grafana · Prometheus · operator · kube-state-metrics 는 `monitoring-pool`. shared 적용(`s1-monitoring.txt`). 로컬 3000 의 vite 서버는 세션 시작 전에 사용자 결정으로 종료했다. port-forward 3000 · 9090, Grafana `admin:admin` 200 |
| 13:5x~13:55:07 | S2 배포 | `deploy-overlay.sh k8s/overlays/gke-d078-contention`(digest 치환본) exit 0. kafka 선행, 토픽 30개 생성 · 파티션 수 일치(`w-deploy.txt`) |
| 13:55:14~13:57:47 | S2 배포 | payment Secret 에 Toss smoke 값, payment 재기동, 전체 rollout(`w-toss-rollout.txt`) |
| 13:57:59 | S2 §3.3 | 콜드 기동(`w-first-deploy.txt`): order 2 · payment 2 · product 2 · 2 · 2 · user 2 재시작, 모두 exit 1, 원인 전부 `ConnectException: Connection refused`(MySQL 기동 전). Killing 1건은 Toss 재기동으로 교체된 이전 payment Pod 이고 **startupProbe 로 인한 kill 0**. D-114: `/var/lib/kafka/data` `root:appuser` setgid, `logs` `appuser:appuser`. D-122: kafka-pvc · mysql-pvc 10Gi, `df` 10,218,772KiB(D-124 와 같다). `@@performance_schema` 1 |
| 13:58:24~13:58:3x | S2 게이트 1 | 사용자 시드 451(450 + admin). gateway port-forward 18080, 인증 왕복 게이트 PASS. `users.csv` 재생성 결과가 기존과 같다(sha256) |
| 13:58:41~14:01:25 | S2 게이트 1 | 상품 1,000개, 가격 캐시 1000/1000, `PRODUCT_IDS` 1,000개(3,892바이트) → loadgen `/tmp/product-ids.txt`(1,000개 확인). gateway 내부 LB `10.178.0.16` |
| 14:01:4x~14:01:56 | S2 게이트 2 | 429 프로브 PASS(429 8,935건, `s2-ratelimit-probe.txt`) |
| 14:02:01~14:02:28 | S2 게이트 3 | 토픽 상태 가드 exit 0(토픽 30개 파티션 · config 일치, 업무 group 22개 전 파티션 할당, `s2-topic-guard.txt`) |
| 14:02:43~14:08:06 | S3 C0 | 워밍업 w1(contend, USERS 450 · RPS 170 · 60s, `J4=1 J4_DELAY=125 MYSQL_SAMPLE=1`). k6 exit 99 무효(드롭 7,239 > 102), 수락 2,962. 배수 outbox 0 까지 93초 · lag 0 까지 109초. DLQ order 0 · product 3(전부 낙관락), RESERVED 2,959 + DLQ 3 = 2,962, 음수 재고 0. 새 수집물(`ps` · `rtt` · `cpu` PSI · sampler 112줄 · lag host · listener)이 모두 찍혔고 `?` 0 |
| ~14:09 | 하네스 편차 ① | w1 의 lag 표본 간격이 부하 전 13~15초, 부하 중 23~25초였다(의도 5초). 표본마다 kafka 컨테이너 안에서 `kafka-consumer-groups.sh` JVM 이 떠서 브로커의 CPU 한도(500m)를 나눠 썼다(run 동안 kafka 스로틀 비율 0.546). 이대로면 측정 run 이 전부 D-128 §4.5 "표본 간격 15초 초과" 로 무효다. 조회를 측정 격리 노드(`monitoring-pool`)의 도구 Pod(`loadtest/k8s/kafka-lag-probe.yml`, 브로커와 같은 이미지)에서 `kafka:29092` 로 하게 바꾸고, 표본 시작을 5초 고정 주기로 했다. 준비되지 않으면 부하 전에 exit 6. 측정 대상(앱 · 브로커 설정)은 그대로이고, 하네스가 브로커에 걸던 부하를 뺀 것이다. 측정 run 은 모두 고친 하네스로 돈다 |
| ~14:09 | 하네스 편차 ② | `d128-judge.py` 를 w1 에 돌리자 product · payment Pod 의 DB 서버 시간이 `?` 였다. 수집 SQL 이 `COUNT_STAR > 0` 행만 남겨 run 중에 처음 생긴 문장 종류(`rollback` · `delete`)는 before 행이 없는데, 차분이 이를 모름으로 읽어 그 Pod 의 DB 값 전체를 버렸다. ps 에 한해 before 가 없으면 0 에서 시작한 것으로 읽게 고쳤다(after 가 없으면 그대로 모름). 판정 규칙과 경계는 바꾸지 않았다 |
| ~14:10~14:15 | 하네스 시험 | 시험 60개 통과(하네스 28 · 판정 17 · 재고 소진 15). 주입: 예전 주기(조회 뒤 5초 쉼)로 되돌리면 2초 조회 대역에서 간격 7~8초로 실패, ps 0 처리를 빼면 새 판정 시험 실패 |
| 14:17:56~14:23:42 | S3 C0 | 워밍업 w2(고친 하네스 첫 run). k6 exit 99 무효(드롭 4,153), 수락 6,048, 워밍업 미수렴(w1 대비 +104.2%). 배수 outbox 95초 · lag 125초. DLQ product 5(낙관락), RESERVED 6,043 + DLQ 5 = 6,048, 음수 재고 0. lag 표본 간격 5초 54회 · 6초 3 · 7초 1 · 9초 1 |
| 14:23:57~14:29:48 | S3 C0 | 워밍업 w3. k6 exit 99 무효(드롭 1,956), 수락 8,244, 미수렴(+36.3%). 반복 p95 4.45초(w1 13.8 · w2 6.7). DLQ product 4, RESERVED 8,240, 음수 재고 0 |
| ~14:30 | 원인 조사 | 부하 중(14:26:50Z) 노드 `7wwf` CPU 3.83/4코어, `vkrn` 1.02. `7wwf` 에 mysql · kafka · order · payment · gateway 1 · product 2 가 있었다(요청 합 3.0코어). 주문 생성 p50 1.6초 · p95 2.5초(D-124 HTTP p95 67ms). 동기 주문 경로 코드는 D-124 뒤 리스너 id 두 파일뿐이다. 계획 §4.3 은 배치를 정하지 않았고 D-124 W 배치는 기록이 없다 |
| 14:32~15:10 | 사용자 결정 | 선택지(중단 후 PR · 수동 재배치 · 규칙대로)를 보고했다. 사용자가 "지금 근본적으로 고칠 수 없나" 를 물었고, 역할별 배치를 저장소에 고정하고 세션을 유지한 채 PR 머지 뒤 재배포하는 안을 냈다. 결정: 3노드 역할 분리(data · sync · consumer), 세션 상한 4시간 |
| 15:11:04~15:13:24 | S1b | 노드 풀 `sync-pool` · `consumer-pool`(`e2-standard-4` × 1, 라벨 `peekcart.io/role=sync` · `consumer`) 생성(`s1b-role-pools.txt`) |
| ~15:12 | 절차 편차 | `CLOUDSDK_ACTIVE_CONFIG_NAME` 을 빠뜨린 `kubectl get nodes` 한 번이 기본 gcloud 계정 토큰을 받아 세션 전용 인증 캐시(`.cache/kube/gke_gcloud_auth_plugin_cache`)에 남겼고, 다음 호출도 그 토큰으로 거부됐다(읽기, 변경 없음). 앞선 같은 누락 호출들은 peekcart 토큰 캐시가 살아 있어 동작했다. 캐시를 지우고 두 변수를 붙여 다시 받았다(계정 `rlarbdlf222@…`). 이후 모든 호출에 두 변수를 붙인다 |
| 15:13:51~15:23:00 | S1b | `kubectl delete ns peekcart`(재배포 전 정리), default-pool 1노드로 축소(`7wwf` 유지), default-pool 라벨 `peekcart.io/role=data`(`--quiet`, 노드 재생성 없음). 노드: data `7wwf` · sync `0h2t` · consumer `kmxr` · monitoring `hjbl`(`s1b-data-pool.txt`) |
| 15:0x~15:20 | 배치 PR | PR #288: `k8s/components/role-placement`, 러너 부하 전 배치 검사(exit 7), lag 도구 Pod(exit 6) · 5초 고정 주기, 판정 ps 0 처리, 렌더 시험, 계획 §4.3 · §4.5 · §4.6 · §4.7. 로컬 시험 61개 · lint 14종 통과. 첫 CI 는 렌더 시험 메시지가 ADR-0015 라벨 검사(`service: ?peekcart`)에 걸려 실패했고 메시지를 고쳤다 |
| ~15:33 | 머지 | PR #288 CI 통과(19 pass · 0 fail) 뒤 머지, **세션 main `c13c504e`**. main CI 49577520290 성공, GHCR 6개 digest = 배포 digest(코드 무변경). 치환 재적용, 렌더 자리표시 0 |
| 15:3x~15:39:34 | S2 재배포 | `deploy-overlay.sh k8s/overlays/gke-d078-contention` exit 0(토픽 30개 일치, `w2-deploy.txt`), Toss smoke · payment 재기동 · 전체 rollout(`w2-toss-rollout.txt`) |
| 15:39:43 | S2 §3.3 | 배치: data `7wwf`(mysql · kafka · redis) · sync `0h2t`(gateway 2 · order · user) · consumer `kmxr`(product 3 · payment). 콜드 기동 재시작 order 1 · product 1 · user 1, 원인 전부 `Connection refused`. Killing 은 Toss 재기동 교체 1건, startupProbe kill 0. D-114 · D-122 같음, `@@performance_schema` 1(`w2-first-deploy.txt`) |
| 15:40:02~15:44:06 | S2 게이트 | 사용자 시드 451, 인증 왕복 PASS, 상품 1,000개 · 캐시 1000/1000 → loadgen, gateway LB `10.178.0.19`, 429 프로브 PASS(9,079건, 첫 실행은 판정 줄을 tail 로 잘라 다시 돌렸다), 토픽 가드 OK(`s2b-*`) |
| 15:44:55 | S3 | 배치 전 run 은 `s3/c0-unplaced/` · `s3-w*-unplaced.log` 로 옮겨 보존. 순서 스크립트(`session-scripts/s3-sequence.sh`) 첫 실행은 `${prev:+PREV_RUN=…}` 를 환경 변수 자리에 둔 탓에 bash 가 명령으로 읽어 부하 없이 실패(exit 127). `PREV_RUN="$prev"` 로 고쳐 15:45:11 에 다시 시작 |
| 15:45:11~15:50:48 | S3 C0 | 워밍업 w1(배치 고정 뒤). k6 exit 99 무효(드롭 2,707), 수락 7,493(배치 전 w1 2,962 · D-124 w1 5,440). 주문 생성 p50 1.7초 · p95 2.9초, 반복 p95 5.4초. 부하 중(15:48Z) 노드 CPU data 2.06 · sync 2.73 · consumer 1.89 · monitoring 1.03 으로 포화 노드 없음. order-service 1.23코어 · 스로틀 비율 0.39(한도 2코어). Grafana · Prometheus port-forward 가 노드 풀 변경 즈음 끊겨 있어(`lost connection to pod`) w1 annotate 2건이 실패했다. 다시 열었다 |
| 15:50:48~15:56:48 | S3 C0 | 워밍업 w2. k6 exit 0 유효(드롭 0), 수락 10,201, 미수렴(w1 대비 +36.1%). HTTP p50 34ms · p95 375ms. 배수 outbox 66초 · lag 156초. lag 최대 product order.created 7,197 · payment order.created 6,495 · order stock-result 595. DLQ product 6(전부 낙관락, 낙관락 실패 전달 39회), RESERVED 10,195 + 6 = 10,201, 음수 재고 0. lag 표본 간격 최대 8초 |
| 15:56:48~16:02:48 | S3 C0 | 워밍업 w3. k6 exit 0 유효, 수락 10,201, **수렴**(+0.0%). HTTP p50 26ms · p95 43.5ms(D-124 67ms). 배수 outbox 37초 · lag 155초. DLQ product 7(낙관락, 실패 전달 40회), RESERVED 10,194, 음수 재고 0. 측정 run c1 부터 이어 시작 |
| 16:02:48~16:08:36 | S3 C0 | 측정 c1(contend). k6 exit 0 유효, 수락 10,201. HTTP p50 28.6ms · p95 94ms. 배수 outbox 69초 · lag 141초. DLQ product 9(낙관락, 실패 전달 51회), RESERVED 10,192, 음수 재고 0 |
| 16:08:36~16:13:43 | S3 C0 | 측정 s1(spread). k6 exit 0 유효. HTTP p50 29.1ms · p95 54ms. 배수 outbox 13초 · lag 104초. DLQ 0, RESERVED 10,201, 음수 재고 0 |
| 16:13:43~16:20:01 | S3 C0 | 측정 c2(contend). k6 exit 0 유효. HTTP p50 26.7ms · p95 47.7ms. 배수 outbox 97초 · lag 174초. DLQ product 3(낙관락, 실패 전달 44회), RESERVED 10,198, 음수 재고 0 |
| 16:20:01~16:25:08 | S3 C0 | 측정 s2(spread). k6 exit 0 유효. HTTP p50 28.4ms · p95 52.9ms. 배수 outbox 12초 · lag 103초. DLQ 0, RESERVED 10,201, 음수 재고 0 |
| 16:25:08~16:31:34 | S3 C0 | 측정 c3(contend). k6 exit 0 유효(드롭 34 ≤ 102), 수락 10,166. **HTTP p50 835ms · p95 1.87초**(c1 · c2 p95 94 · 48ms). 배수 outbox 57초 · lag 180초. DLQ product 5(낙관락, 실패 전달 38회), RESERVED 10,161, 음수 재고 0 |
| ~16:33 | 관찰 | c3 지연 원인: 부하 중 order-service Hikari 풀이 찼다(active 10/10, pending 182~190, 획득 평균 0.51~0.55초, Prometheus). order-service 의 `/api/v1/orders` · `/api/v1/cart/items` 서버 평균 0.58~0.61초(c2 0.02초). CPU 는 order 1.28 · mysql 1.28코어, 스로틀 0.002 이하, 노드 포화 없음. 같은 붕괴가 배치 뒤 w1(pending 185~191)과 w2 앞부분(40)에도 있었고 w3 · c1 · c2 · s1 · s2 는 0 이다. 풀은 기본값 10 이고 c2 에서도 active 9 였다. RPS 170 에서 동기 경로가 풀 한도 바로 아래에서 돌아, 작은 흔들림에 대기열이 생기면 부하 동안 회복하지 못하는 것으로 읽힌다. D-128 판정은 run 별 실제 유입(c3 145/s)으로 계산하므로 판정 입력은 유효하다. 세션 중에는 설정을 바꾸지 않는다(§4.5). 기록 PR 에서 후속으로 남긴다 |
| 16:31:34~16:37:06 | S3 C0 | 측정 s3(spread). k6 exit 0 유효. HTTP p50 37.4ms · p95 388ms(order-service Hikari pending 최대 63, 부분 대기). 배수 outbox 14초 · lag 129초. DLQ 0, RESERVED 10,201, 음수 재고 0. 순서 스크립트 SEQ_DONE. 측정 6회 모두 유효라 재시도 없음 |
| 16:37:11 | D-131 | 재고 소진 run x1 시작(`session-scripts/x1.sh`, `STOCK=1000`, J4 · sampler 없음) |
| 16:37~16:40 | S4 | `d128-judge.py` 6회 → `d128-judge.txt`(exit 0, 제외 0). export `D128=1` 74개 전부 시계열 있음(`s4-export.txt`, exit 0). Hikari 붕괴 근거로 `d078-2` 를 w1 · w2 와 측정 6회에 더 export(`s4-export-hikari.txt`, 24개): order-service pending 최대 w1 191 · w2 40 · c3 190 · s3 63, 나머지 0. 인증 프록시(3001) 뒤 캡처 계획 74장(`grafana/capture-plan.tsv`, `session-scripts/s4-capture-plan.sh`) 촬영 시작. x1 은 속도 측정이 아니고 캡처는 monitoring 노드와 로컬만 쓰므로 x1 과 겹쳐 돌렸다 |
| 16:37:11~16:42:56 | D-131 | x1(contend, `STOCK=1000`). k6 exit 0 유효(드롭 0), 주문 10,200. 배수 outbox 133초 · lag 141초. 판정 exit 0 위반 없음(`s3/c0/x1-stockout.txt`): 판매 × PENDING 확정 1,000, 재고 부족 × CANCELLED 9,200. K1 판매 1,000 = 초기 재고(반환 0), K2 음수 재고 0 · 판매 상품 감소 1,000 = 원장 수량 · 다른 상품 변화 0, K3 재고 부족 거절 9,200 = 10,200 − 1,000. x2 불필요 |
| 16:39~16:41 | S4 | 캡처 74장 전부 `ok`(`grafana/capture.txt`, exit 0). 환경 지문(`environment-fingerprint.txt`, 노드 역할 라벨 · 배치 포함, GKE 1.35.9-gke.1673001). MySQL 내구성 변수(`s4-mysql-variables.txt`: `sync_binlog` 1, `innodb_flush_log_at_trx_commit` 1, `innodb_flush_method` fsync, buffer pool 128MiB, `max_connections` 151) |
| 16:43:2x | S5 | port-forward 3개(Grafana 3000 · Prometheus 9090 · gateway 18080)와 인증 프록시(3001) 종료, 포트 4개 해제 |
| 16:43:38~16:45:01 | S5 | `kubectl delete ns peekcart`(`s5-ns-delete.txt`, NotFound 확인) |
| 16:45:05 | S5 | `cleanup.sh --dry-run`(`CLUSTER_NAME=peekcart-d078 LOADGEN_NAME=peekcart-d078-loadgen`): 클러스터 · loadgen 만 가리킴, 미부착 disk · 예약 IP 없음(`s5-cleanup-dryrun.txt`) |
| 16:45:14~16:50:35 | S5 | 실제 정리 exit 0(`s5-cleanup.txt`). 클러스터 · loadgen 삭제, 클러스터 삭제 뒤 남은 미부착 PVC disk 1개(`pvc-d94add61…`) 회수. 잔여 0 검증: clusters · instances · disks · addresses · forwarding-rules · backend-services · health-checks 모두 0. **클러스터 가동 13:41:44~16:50 약 3시간 9분** |
| 16:4x | S5 | 치환 파일 7개 `git restore`(overlay 3개 · base SA/SPC 4개), 추적 파일 변경 0, `k8s/` 에 프로젝트 id 잔여 0. k6 요약 13개의 `setup_data.tokens`(450개씩)를 걷어내고 `tokens_removed` 로 남겼다(`captures.md` §세션 뒤 정리). 기록에 JWT · 자격증명 형태 문자열 0 |
| 16:51 | S5 | 남은 것: AR `peekcart`, Secret Manager 시크릿 4개, GSA 2개(`peekcart-{gateway,user}-signer`), 프로젝트 기본 방화벽 규칙 4개. 결제 연결은 아직 켜져 있다 |
| ~16:55 | S5 | 사용자 결정: AR `peekcart` · 시크릿 4개 · GSA 2개를 다음 과금 세션(D-128 P6 + D-129 P8 · P14)까지 남긴다. 다음 세션 S0 에서 존재를 다시 확인한다. 결제 연결 해제는 사용자가 한다 |
| ~18:00 | S5 | 사용자가 결제 연결을 해제했다(`billingEnabled: false`, 기록 PR #289 머지 뒤). 클러스터는 16:50 에 지워져 그 뒤 과금 자원은 남긴 AR · 시크릿 · GSA 뿐이다 |
