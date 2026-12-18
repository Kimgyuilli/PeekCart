# D-129 세션(D-128 P6) timeline (2026-12-18)

계획: `docs/plans/D-129.md` §5 · §5.1(D-128 P6). 이미지는 main `c189ec84`(#296)에서 승격했다. 세션 중 하네스 결함 둘을 고쳐
#297(`d24fa380`)로 머지했다. 결과는 D-128 §4.10 이다. P6 이 통과하지 못해 D-129 측정(S0 이후)은 돌지 않았다. 시각은 UTC 다.

## S0 (클러스터 없음)

- 남은 클러스터 · VM · 디스크 · IP 0. AR `peekcart` 있음. 시크릿 4개 있음. 서명 키 v1 enabled, SPKI 앞 16자 `908f1da22b4db672` ·
  `17df680623f50fe6` 로 local-keys · ConfigMap 과 같다. Slack 시크릿 2개는 버전 없음. GSA 2개는 각자 자기 서명 키에만 `secretAccessor`.
- 이미지(AR, 태그 `c189ec84`): gateway `cace1dfde46b` · user `00067114c3bd` · product `60c75731598d` · order `d680a4594861` ·
  notification `872ad6a5933d` · pg-stub `d9bf99fc392e`. payment 는 D-129 §P14 before(`18ee764aba9c`, 태그 `before-e37762fe`, amd64)다.
  before 커밋 `e37762fe` 는 `c189ec84` 위의 코드만 역패치(38개 파일, 충돌 없음)이고 push 하지 않았다. jar 에 dispatch 작업자와 V18 이
  없고 payment 풀은 33 이다. 고정은 `session-scripts/session-pin.sh`(커밋하지 않는 치환 6개 파일)다.
- 결제 연결 10:39(사용자 승인). 예산 알림 ₩20,000(50 · 90 · 100 · 150%) 그대로다.

## 타임라인

| 시각 | 단계 | 내용 |
|---|---|---|
| 10:47:46 | S1 | 클러스터 `peekcart-d078` 생성 시작(`s1-start.txt`). 상한 4시간은 14:47Z 다. GKE 1.35.9-gke.1673001 |
| 10:52 | S1 | 클러스터 exit 0. 역할 노드 풀 첫 시도는 zsh 가 `$spec` 을 나누지 않아 실패(`s1-role-pools-failed-zsh.txt`), 명령을 풀어 써서 다시 만들었다(`s1-role-pools.txt`, 10:54). default-pool 1대(data) · sync · consumer(e2-standard-4) · monitoring(e2-standard-2, taint) |
| 10:55~10:58 | S1 | loadgen 10.178.0.20, k6 v2.2.0(sha `b5a8003c86f3`). WI 바인딩 2, CSI 1.6.1 + provider-gcp v1.17.0, kube-prometheus-stack 91.4.0(helm exit 0 10:58). k6 파일 sha 대조 일치(`s1-loadgen-files.txt`) |
| 11:03 | S2 | `gke-d129-payment` 배포 exit 0(토픽 30개 일치, `s2-deploy.txt`). 더미 Toss 시크릿 적용 뒤 rollout |
| 11:14 | S2 | pg-stub CrashLoop: Service `pg-stub` 이 주입한 `PG_STUB_PORT=tcp://…:8080` 이 stub 의 포트 설정을 덮었다. 클러스터에 `enableServiceLinks: false` 를 적용해 기동(`s2-pgstub-fix.txt`), 같은 수정을 #297 로 냈다 |
| 11:14 | S2 | 첫 배포 확인(`s2-first-deploy.txt`): 배치 정상. order · user 가 기동 중 Connection refused 로 1회 재시작, startup probe 실패 14회 · startup kill 0. `performance_schema` 1, `max_connections` 300 |
| 11:15~11:19 | S2 | 게이트: 사용자 시드 451, 인증 PASS, 상품 1,000 · 캐시 1,000/1,000, rate limit PASS(429 3,890회), 토픽 가드 OK(30 토픽 · 22 group) |
| 11:19~11:24 | P8 | 첫 관통 r1 이 exit 9: 환불이 없는 run 에서 `refunds.tsv` 가 빈 파일이었다. mysql `-B` 는 0행이면 머리글도 내지 않는다. 러너가 머리글을 쓰게 고치고 대역 mysql 도 실제처럼 바꿨다(#297). 원래 출력은 `d129/before/p8-exit9/` |
| 11:41 | P8 | r1(`MIX=basic`, `POD_KILL_AT=10`) exit 0, 판정 통과(승인 61, CHARGED 58 · DECLINED 3, Pod 종료 확인) |
| 11:46 | P8 | r2(`MIX=delay`) exit 0, 판정 통과 |
| 11:47 | P8 | 가드: `TOSS_BASE_URL` 을 실제 Toss 로 바꾸자 러너가 부하 전 exit 6. `http://pg-stub:8080/v1` 로 되돌렸다(`p8-guard.txt`) |
| 11:48 | P6 | 토픽 가드 재확인 OK(`s3-topic-guard.txt`). 순서 스크립트 시작(`session-scripts/p6-sequence.sh`, `s3-sequence.log`) |
| 11:48~11:54 | P6 | w1 무효(dropped 2,398 > 102) |
| 11:54~11:59 | P6 | w2 유효, 워밍업 미수렴(수락 7,803 → 10,158, +30.2%). §5.1 이 워밍업을 두 번으로 고정해 그대로 s1 로 갔다 |
| 11:59~12:03 | P6 | s1(spread) 유효, dropped 0 |
| 12:03~12:08 | P6 | c1(contend) 유효 |
| 12:08~12:14 | P6 | x1(재고 소진) 유효, K1~K3 통과(`s3/c0/x1-stockout.txt`) |
| 12:14 | 판정 | `d128-judge.py s1 c1` → **P6 실패**(s1 업무 group 4개 모두 밀림, `d128-judge.txt`). order Hikari 대기 최대 0(`p6-hikari-pending.txt`). ADR-0051 D7 되돌림 조건이 글자대로 성립했으나 세션 안에서는 바꾸지 않았다. R4 리스너 밖이 음수(-19ms)라 판정 스크립트의 단일 스레드 가정을 의심했다 |
| 12:14 | S4 | P6 실패로 D-129 측정은 건너뛰고 §5 의 7 로 갔다 |
| 12:15 | S4 | export `D128=1` 44개 전부 시계열 있음(`s4-export.txt`, exit 0). 인증 프록시(3001) 뒤 캡처 36장 전부 `ok`(`grafana/capture.txt`). 환경 지문, MySQL 변수(`s4-mysql-variables.txt`), MySQL 메모리 최대 698.7MiB(`p6-mysql-memory.txt`) |
| 12:16~12:23 | S5 | namespace 삭제, `cleanup.sh --dry-run`(대상 클러스터 · loadgen 뿐) 뒤 실제 삭제. 잔여 7종 모두 0(`s5-cleanup.txt`) |
| 12:23:54 | S5 | 치환 6개 파일 `git restore`, `k8s/` 에 프로젝트 id 잔여 0. 결제 연결 해제(`billingEnabled: False`). AR · 시크릿 · GSA 는 남겼다 |

## 세션 뒤

- 판정 스크립트가 R4 에서 Pod 주기를 스레드 하나의 시간으로 읽었다. Pod 주기와 스레드 주기를 따로 내도록 고치고 같은 원자료로
  다시 냈다(`d128-judge-r4-threads.txt`). 리스너 밖은 0.5~3.8ms 로 돌아왔다. P4 원자료의 수치는 바뀌지 않는다.
- 사용자 결정(2026-12-18): ADR-0051 되돌림은 다음 P6 세션의 조건부 UPDATE 유무 비교로 정한다(ADR-0053).
- 비용: 가동 약 1.6시간, 단가(D-129 §5.2) 기준 약 $1.2~1.3. 익일 과금 확인은 다음 세션 S0 에서 한다.
- 기록 정리(`loadtest/captures.md` §세션 뒤 정리): k6 요약의 `setup_data.tokens` 는 러너가 회수 때 걷어냈다. 기록에 JWT 모양 문자열 0.
  무효 run(w1)의 캡처는 뜨지 않았다. 판정 입력은 w1 도 남겼다.
