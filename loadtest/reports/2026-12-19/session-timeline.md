# D-129 세션(D-128 P6 재측정 · ADR-0053 비교) timeline (2026-12-19)

계획: `docs/plans/D-129.md` §5 · §5.1 · §5.1.1. 자원은 ADR-0054(MySQL 전용 db 노드, 상한 3500m, order 둘)다. 세션 main 은
`5d10e933`(#305)이다. 시각은 UTC 다(로컬 날짜 2026-12-19, UTC 로는 12-18 23시부터).

## S0 (클러스터 없음)

- 세션 전 정정: ADR-0053 비교 run 과 판정을 §5.1.1 에 고정하고 §5.2 비용에 0.7시간을 더했다(#304). 사용자가 정정 비용(약 3.6시간,
  $3.3~3.6, 상한 4시간)으로 다시 승인했다.
- main CI 가 `f36643fc` 에서 멱등 시험의 집계 확인(COMMIT 1건)으로 실패했다. MySQL 이 OK 를 보낸 뒤에 문장을 요약에 더하는 경합이라
  기대 COMMIT 수까지 기다리게 고쳤다(#305). `5d10e933` 의 첫 CI 는 user-service Testcontainers 기동 시간 초과로 실패했고 실패 job
  재실행으로 통과했다(코드 무관).
- 남은 클러스터 · VM · 디스크 · IP · forwarding rule · target pool 0(`s0-leftover.txt`). AR `peekcart`, 시크릿 4개(서명 키 v1
  enabled, Slack 2개 버전 없음), GSA 2개는 각자 자기 서명 키에만 `secretAccessor`. 서명 키 SPKI 앞 16자 `908f1da22b4db672` ·
  `17df680623f50fe6` 로 지난 세션과 같다(`s0-state.txt`).
- 이미지(AR, 태그 `5d10e933…`, `s0-promote.txt`): gateway `c669da88b22e` · user `61073e9173f7` · product(after) `388e88f2d306` ·
  order `2f6037ceb894` · payment(after) `e09953a929b9` · notification `d0a0c73dc066` · pg-stub `d9bf99fc392e`(소스가 #281 뒤로 같아
  지난 세션 이미지). payment before `2a2b80190a88`(커밋 `e347e8c2`, #282 · #283 운영 코드 역패치 23개 파일, V18 · dispatch 작업자
  없음, 풀 33), product without `5ad7ac9434ad`(커밋 `5a44894f`, #291 docs 제외 역패치 21개 파일, 조건부 UPDATE 없음). 두 측정 커밋은
  push 하지 않았다. 고정은 `session-scripts/session-pin.sh`(커밋하지 않는 치환 6개 파일)다.
- 결제 연결 23:02:45Z(사용자 승인).

## 타임라인

| 시각 | 단계 | 내용 |
|---|---|---|
| 23:22:11 | S1 | 클러스터 `peekcart-d078` 생성 시작(`s1-start.txt`). 상한 4시간은 03:22Z 다. GKE 1.35.9-gke.1673001, exit 0 23:27:39 |
| 23:28~23:31 | S1 | 역할 노드 풀 db · sync · consumer(e2-standard-4) · monitoring(e2-standard-2, taint) 각 1대, default-pool 은 data(`s1-role-pools.txt`). loadgen 23:28 |
| 23:31 | S1 | 세션 kubeconfig 의 인증 캐시에 다른 계정 토큰이 들어갔다(`CLOUDSDK_ACTIVE_CONFIG_NAME` 없이 kubectl 1회, 권한 거부로 아무것도 바뀌지 않음). 그 캐시 파일만 지우고 다시 받았다 |
| 23:32~23:40 | S1 | WI 바인딩 2, CSI 1.6.1 + provider-gcp v1.17.0, kube-prometheus-stack 91.4.0. k6 v2.2.0(sha `b5a8003c86f3`), 스크립트 4개 sha 지난 세션과 같음(`s1-loadgen-files.txt`) |
| 23:45 | S2 | `gke-d129-payment` 배포 exit 0(토픽 30개 일치, `s2-deploy.txt`). 더미 Toss 값 뒤 rollout, 9개 Deployment 모두 완료 |
| 23:48 | S2 | 첫 배포 확인(`s2-first-deploy.txt`): 배치 정상(mysql 은 db 노드), MySQL 상한 3500m · 요청 3, `performance_schema` 1, `max_connections` 300. 앱 Pod 는 MySQL 준비 전 기동으로 1회씩 재시작(Communications link failure) |
| 23:49~23:52 | S2 | 게이트: 사용자 451, 인증 PASS, 상품 1,000 · 캐시 1,000/1,000, rate limit PASS(429 2,313회), 토픽 가드 OK(30 토픽 · 22 group) |
| 23:52~23:59 | P8 | 첫 r1 은 P8 정의(초당 2건, 30초)를 빠뜨리고 기본값(초당 20건)으로 돌렸다. 부하 판정 무효(dropped 591), 정합성 통과. 수치는 쓰지 않는다(`p8-r1.log`) |
| 00:00~00:11 | P8 | r1b(`MIX=basic`, `POD_KILL_AT=10`) · r2(`MIX=delay`) 초당 2건 30초, 모두 exit 0 · 판정 통과(승인 60 · 61건) |
| 00:11~00:12 | P8 | 가드: `TOSS_BASE_URL` 을 실제 Toss 로 바꾸자 러너가 부하 전 exit 6. stub 으로 되돌렸다(`p8-guard.txt`) |
| 00:13 | P6 | 토픽 가드 재확인 OK. 순서 스크립트 시작(`session-scripts/p6-sequence.sh`, `s3-sequence.log`) |
| 00:13~00:38 | P6 | w1 · w2 · s1 · c1 무효(k6 dropped 2,550 · 912 · 408 · 326 > 한도 102), x1 유효. w2 워밍업 미수렴(+21.4%) |
| 00:30 | P6 | s1 원자료로 원인 확인: sync 노드 부하 구간 3.47코어(할당 가능 3.92코어의 89%, gateway 2개 1.41 + order 2개 2.04), order Pod PSI 0.85 · 0.83(스로틀 0), 요청 p95 2,558ms(지난 세션 204ms). MySQL 은 db 노드에서 1.08코어, 스로틀 0 · PSI 0.04 |
| 00:38 | P6 | 사용자에게 다음 단계를 물었다(선택지: s2 까지 돌고 정리). 답이 05:51 에 왔고 그동안 클러스터가 유휴로 돌았다 |
| 05:51 | S4 | 상한 4시간(03:22Z)을 넘어 s2 · ADR-0053 비교 · D-129 측정을 돌지 않고 export 로 갔다. export `D128=1` 44개(시계열 없는 6개, `s4-export.txt`, exit 0), 환경 지문, MySQL 변수. Grafana 캡처는 시간 초과로 건너뛰었다 |
| 05:52~05:59 | S5 | namespace 삭제, `cleanup.sh --dry-run`(대상 클러스터 · loadgen 뿐) 뒤 실제 삭제. 미부착 디스크 1개 회수, 잔여 7종 모두 0(`s5-cleanup.txt`) |
| 05:59:19 | S5 | 치환 6개 파일 `git restore`, `k8s/` 에 프로젝트 id 잔여 0. 결제 연결 해제(`billingEnabled: False`). AR · 시크릿 · GSA 는 남겼다 |

## 결과

- D-128 P6: 실패. 유효한 spread run 이 없다(s1 무효, s2 는 상한 초과로 돌지 않음). `d128-judge.txt` 는 s1 · c1 을 모두 무효로 뺐다.
- 정합성: s1 · c1 · x1 음수 재고 0. x1 K1~K3 통과(판매 1,000 = 초기 재고, 재고 부족 거절 9,200, `s3/c0/x1-stockout.txt`).
- ADR-0054 D4: MySQL 은 경계 안(스로틀 0, PSI 0.04, 1.08코어 / 상한 3.5). sync 노드는 경계 밖(3.47코어, 89%, 시스템 Pod 몫
  제외). order 두 Pod 는 스로틀이 없지만 노드 경합으로 PSI 0.85 다. 원인은 order 둘을 gateway 둘과 같은 sync 노드에 둔 배치다.
- ADR-0053 비교와 D-129 측정은 돌지 않았다. ADR-0051 은 판정 없이 그대로다.

## 비용

- 가동: 클러스터 23:22Z ~ 삭제 약 05:58Z, 약 6.6시간. 단가(D-129 §5.2, 시간당 약 $0.91~1.01) 기준 약 $6.0~6.7.
- 승인한 상한(4시간, 약 $3.6~4.0)을 약 2.6시간, 약 $2.4~2.7 넘었다. 측정 중 사용자 질문의 답을 기다리는 동안 클러스터를 유휴로
  두었고, 상한 시각에 스스로 정리하는 장치가 없었다. 익일 과금 확인은 다음 세션 S0 에서 한다.
