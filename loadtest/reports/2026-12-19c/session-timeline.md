# 2026-12-19c 세션 (D-129 R1 · R4 재측정)

#309 로 Pod 삭제를 k6 setup 끝(`LOAD_START`)부터 세게 고친 뒤 R1 · R4 만 다시 돌았다. 자원은 2026-12-19b 와 같다. 시각은 UTC 다.

| 시각 | 단계 | 내용 |
|---|---|---|
| 10:51:32 | S0 | 결제 연결. 잔여 0. 첫 클러스터 생성은 결제 반영 전이라 403, 1분 뒤 재시도 성공(10:53~10:58) |
| 10:59~11:05 | S1 | 역할 노드 풀 4개, loadgen, WI, CSI, monitoring. k6 sha 같음, loadgen 의 k6 스크립트에 `LOAD_START` 있음 |
| 11:05~11:22 | S2 | 배포 exit 0. MySQL 이 Pending: kube-dns · konnectivity 가 db 노드에 먼저 올라가 요청 3000m 이 들어가지 않았다. db 노드를 cordon 하고 두 Pod 를 옮긴 뒤 uncordon(`s2-db-node-fix.txt`), 앱 재시작 |
| 11:22~11:26 | S2 | 게이트: 사용자 451, 인증 PASS, 상품 1,000, rate limit PASS(429 6,626회), 토픽 가드 OK |
| 11:26~11:39 | D-129 | w-before 유효, R1(before, Pod 삭제 t0+111초 = 부하 시작 약 30초 뒤) |
| 11:39 | D-129 | after 전환 직후 가드가 종료 중인 before Pod 를 읽어 w-after exit 6(부하 없음). Pod 하나가 될 때까지 기다리게 고쳐 이어 돌았다 |
| 11:40~12:07 | D-129 | w-after 유효, R4 × 3(Pod 삭제 t0+111~112초) |
| 12:07~12:13 | S5 | events · 환경 지문, namespace 삭제, 정리(잔여 7종 0), 결제 해제 12:13:41, 이미지 고정 되돌림 |

## 결과

- 네 run 모두 불변식 통과, PG 호출 전 중단 0건.
- 네 run 모두 k6 부하 판정 무효(`prepare_rejected` 435~597). payment 가 replica 1개라 Pod 가 없는 동안 결제 준비 요청이 거절된다.
- 크래시 중에도 after 는 READY backlog 최대 3~21, 승인 지연 p50 1.3~1.5초다. before(R1)는 194, 9.3초다.

## 비용

결제 연결 1시간 22분(10:51:32 ~ 12:13:41), 약 $1.2~1.4.
