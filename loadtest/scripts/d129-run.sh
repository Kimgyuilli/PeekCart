#!/usr/bin/env bash
# D-129 결제 부하 run 1개 (docs/plans/D-129.md §4 · §5 · P7). 무효 판정 · 재시도 · 이미지 전환은 run 이 끝난 뒤
# 계획서의 사전 규칙대로 정한다. 관례(디스크 여유, 초기화, exit, 산출 이름, DRY_RUN)는 d078-s3-run.sh 를 따른다.
#
#   SESSION_DIR=loadtest/reports/<날짜> RUN=r2-1 IMAGE=before MIX=delay GW_IP=10.x.x.x bash loadtest/scripts/d129-run.sh
#
# 필수: SESSION_DIR, RUN(w 로 시작하면 워밍업), IMAGE(before·after — 산출 경로와 기록용), MIX(basic·delay·all_ok), GW_IP
# 선택: USERS(300) RPS(20) DUR(60s) POLL_MS(500) WAIT_S(120) PRODUCT_IDS(없으면 loadgen 의 /tmp/product-ids.txt)
#       POD_KILL_AT(부하 시작 뒤 payment Pod 를 지울 초. k6 setup 이 끝나며 남기는 LOAD_START 줄부터 센다. 비우면 지우지 않는다)
#       EXPECT_IMAGE(payment Pod imageID 에 들어 있어야 하는 digest. 주면 다르면 부하 전에 멈춘다)
#       DRAIN_LIMIT(600) CALL_TIMEOUT(300) MIN_FREE_MIB(1024) PROM_URL(http://localhost:9090, port-forward 전제)
#       NS(peekcart) LOADGEN(peekcart-d078-loadgen) ZONE(asia-northeast3-a) DRY_RUN=1
#
# 순서: 디스크 여유 → 가드(부하 전) → stub 기록 비우기 → k6(+ Pod 삭제, + group lag 표본) → 배수
#       → 수집(stub 기록, DB, 재고 불변식, Prometheus, 메타) → d129-verify.py → 초기화 → 디스크 기록.
# exit: 0 통과 · 3 배수 제한 초과(판정은 했다) · 4 초기화 실패 · 5 디스크 여유 부족 · 6 가드 실패(부하 전, lag 도구 Pod 미준비 포함)
#       · 7 불변식 위반 · 8 무효 · 9 대조 입력 오류. 4 > 9 > 8 > 7 > 3 순으로 고른다.
# k6 의 rc 는 exit 에 넣지 않는다. 부하 판정은 k6 로그 첫 줄("부하 판정:")과 times.tsv 에 남는다.
set -uo pipefail
ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
: "${SESSION_DIR:?}" "${RUN:?}" "${IMAGE:?}" "${MIX:?}" "${GW_IP:?}"
case "$MIX" in basic|delay|all_ok) ;; *) echo "MIX 는 basic|delay|all_ok — 받은 값: $MIX" >&2; exit 2 ;; esac

NS="${NS:-peekcart}"
LOADGEN="${LOADGEN:-peekcart-d078-loadgen}"
ZONE="${ZONE:-asia-northeast3-a}"
USERS="${USERS:-300}"; RPS="${RPS:-20}"; DUR="${DUR:-60s}"; POLL_MS="${POLL_MS:-500}"; WAIT_S="${WAIT_S:-120}"
DRAIN_LIMIT="${DRAIN_LIMIT:-600}"; CALL_TIMEOUT="${CALL_TIMEOUT:-300}"; MIN_FREE_MIB="${MIN_FREE_MIB:-1024}"
PROM_URL="${PROM_URL:-http://localhost:9090}"
STUB_URL="http://pg-stub:8080/v1"

case "$SESSION_DIR" in /*) BASE="$SESSION_DIR" ;; *) BASE="$ROOT/$SESSION_DIR" ;; esac
OUT="$BASE/d129/$IMAGE"
case "$RUN" in w*) OUT="$OUT/warmup" ;; esac
P="$OUT/$RUN"

K6_ENV="-e GW=http://${GW_IP}:8080 -e USERS=$USERS -e RPS=$RPS -e DUR=$DUR -e MIX=$MIX -e POLL_MS=$POLL_MS -e WAIT_S=$WAIT_S"
REMOTE_SUMMARY="/tmp/d129-${IMAGE}-${RUN}.json"
K6_CMD="cd /tmp && k6 run --summary-export=$REMOTE_SUMMARY $K6_ENV -e PRODUCT_IDS=\"${PRODUCT_IDS:-\$(cat /tmp/product-ids.txt)}\" /tmp/d129-payment-flow.js"

if [ "${DRY_RUN:-}" = "1" ]; then
    echo "OUT=$P"
    echo "K6=$K6_CMD"
    exit 0
fi
mkdir -p "$OUT"

limited() { perl -e 'alarm shift; exec @ARGV' "$CALL_TIMEOUT" "$@"; }
ssh_lg() { gcloud compute ssh "$LOADGEN" --zone "$ZONE" --tunnel-through-iap --quiet --command "$1"; }
# TSV 덤프(q_tsv, 머리줄은 인자)와 값 하나(q)를 나눠 쓴다. 둘 다 mysql 에서는 -N 으로 행만 받는다.
# 머리줄은 열 이름 인자로 직접 쓴다. mysql -B 는 결과가 0행이면 머리줄도 내지 않아, 빈 표(환불 없는 run)가 열 없는 파일이 되고
# 대조가 입력 오류로 멈췄다(2026-12-18 세션 P8). 질의가 실패하면 머리줄도 쓰지 않는다 — 실패가 0행으로 읽히지 않게 대조의 입력
# 오류(exit 9)로 남긴다.
q_tsv() {
    local db="$1" header="$2" rows; shift 2
    rows=$(limited kubectl -n "$NS" exec -i deploy/mysql -- mysql -N -B -u"$db" -p"$db" "$db" -e "$*" 2>/dev/null) || return 1
    printf '%b\n' "$header"
    if [ -n "$rows" ]; then printf '%s\n' "$rows"; fi
}
q() { local db="$1"; shift; limited kubectl -n "$NS" exec -i deploy/mysql -- mysql -N -B -u"$db" -p"$db" "$db" -e "$*" 2>/dev/null; }
sql_file() { local db="$1" f="$2"; limited kubectl -n "$NS" exec -i deploy/mysql -- mysql -u"$db" -p"$db" "$db" < "$f" 2>/dev/null; }
# stub 이미지에는 python 이 있다. 기록 조회 · 삭제는 Pod 안에서 localhost 로 한다(stub 은 클러스터 밖에 노출하지 않는다).
stub_py() { limited kubectl -n "$NS" exec deploy/pg-stub -- python3 -c "$1" 2>/dev/null; }
STUB_GET='import urllib.request as u; print(u.urlopen("http://localhost:8080/__ledger").read().decode())'
STUB_DELETE='import urllib.request as u; u.urlopen(u.Request("http://localhost:8080/__ledger", method="DELETE")); print("cleared")'
STUB_HEALTH='import urllib.request as u; print(u.urlopen("http://localhost:8080/__health").status)'
pod_field() { kubectl -n "$NS" get pod -l "app=$1" -o "jsonpath={.items[0].status.containerStatuses[0].$2}" 2>/dev/null; }

lag_total() {
    lag_rows | awk -F'\t' '{n++; s += $6} END {print (n ? s : "?")}'
}

# 파티션별 lag 행: group topic partition current log_end lag (D-128 P2). CURRENT 가 '-' 면 아직 커밋이 없어 LOG-END 전체가 밀린
# 양이다. 명령이 실패하거나 파티션 줄이 0개면 아무 줄도 내지 않는다 — 부르는 쪽이 0 이 아니라 모름('?')으로 읽는다.
# 조회는 브로커 컨테이너가 아니라 측정 격리 노드의 도구 Pod 에서 한다(loadtest/k8s/kafka-lag-probe.yml, d078-s3-run.sh 와 같다).
# 브로커 안에서 돌리면 표본마다 뜨는 JVM 이 브로커의 CPU 한도를 나눠 써서 표본 간격이 13~25초로 늘고 브로커도 스로틀된다
# (D-128 2026-12-15 세션 w1).
LAG_PROBE=pod/kafka-lag-probe
lag_rows() {
    local out
    out="$(limited kubectl -n "$NS" exec "$LAG_PROBE" -- /opt/kafka/bin/kafka-consumer-groups.sh \
        --bootstrap-server kafka:29092 --describe --all-groups 2>/dev/null)" || return 0
    echo "$out" | awk 'BEGIN {OFS = "\t"} $3 ~ /^[0-9]+$/ && $5 ~ /^[0-9]+$/ {print $1, $2, $3, $4, $5, ($4 == "-" ? $5 : $5 - $4)}'
}

# run 앞뒤 Pod 지표 원값(D-128 P2). 한 줄은 서비스 · Pod · UID · prometheus 줄이다. 리스너 타이머와 Pod 기동 시각만 남기고,
# 리스너별 레코드당 시간은 d128-listener.py 가 차분으로 낸다.
listener_snapshot() {
    local svc pod uid
    : > "$1"
    for svc in order-service product-service payment-service; do
        for pod in $(kubectl -n "$NS" get pod -l "app=$svc" --field-selector=status.phase=Running -o jsonpath='{.items[*].metadata.name}' 2>/dev/null); do
            uid="$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.metadata.uid}' 2>/dev/null)"
            limited kubectl -n "$NS" exec "$pod" -- curl -s localhost:8080/actuator/prometheus 2>/dev/null \
                | grep -E '^(spring_kafka_listener_seconds_count|spring_kafka_listener_seconds_sum|process_start_time_seconds)\{' \
                | awk -v s="$svc" -v p="$pod" -v u="$uid" '{print s "\t" p "\t" u "\t" $0}' >> "$1"
        done
    done
}

disk_record() {
    local stage="$1" line
    [ -f "$P-disk.tsv" ] || printf 'stage\tdeploy\tpath\tused_mib\tavail_mib\n' > "$P-disk.tsv"
    for spec in mysql:/var/lib/mysql kafka:/var/lib/kafka/data; do
        line="$(limited kubectl -n "$NS" exec "deploy/${spec%%:*}" -- df -Pm "${spec#*:}" 2>/dev/null | awk 'NR==2 {print $3"\t"$4}')"
        printf '%s\t%s\t%s\t%s\n' "$stage" "${spec%%:*}" "${spec#*:}" "${line:-?	?}" >> "$P-disk.tsv"
    done
}

open_approvals() {
    q peekcart_payment "SELECT (SELECT COUNT(*) FROM payment_approvals WHERE status IN ('WAITING_STOCK','READY','CLAIMED','UNRESOLVED','RECOVERY_PENDING'))
                             + (SELECT COUNT(*) FROM payment_refunds WHERE status IN ('REQUESTED','CLAIMED','UNRESOLVED'))"
}
pending_outbox() {
    local total=0 n
    for db in peekcart_order peekcart_product peekcart_payment; do
        n="$(q "$db" "SELECT COUNT(*) FROM outbox_events WHERE status='PENDING'")"
        case "$n" in ''|*[!0-9]*) echo '?'; return ;; esac
        total=$((total + n))
    done
    echo "$total"
}

# --- 디스크 여유 -----------------------------------------------------------------------------------------
disk_record before
if awk -F'\t' -v min="$MIN_FREE_MIB" 'NR > 1 && ($5 !~ /^[0-9]+$/ || $5 < min) {bad=1} END {exit !bad}' "$P-disk.tsv"; then
    echo "[$RUN] 데이터 볼륨 여유가 ${MIN_FREE_MIB}MiB 미만이거나 읽지 못했다 — 부하 전에 멈춘다" >&2
    exit 5
fi

# --- 가드: 부하 전에 멈춘다 (계획서 §4.5) -----------------------------------------------------------------
guard_fail() { echo "[$RUN] 가드 실패: $1 — 부하를 걸지 않았다" | tee "$P-guard.txt" >&2; exit 6; }
effective="$(limited kubectl -n "$NS" exec deploy/payment-service -- printenv TOSS_BASE_URL 2>/dev/null | tr -d '\r')"
[ "$effective" = "$STUB_URL" ] || guard_fail "payment Pod 의 TOSS_BASE_URL='$effective' (기대 $STUB_URL). 실제 Toss 로 나갈 수 있다"
[ "$(stub_py "$STUB_HEALTH")" = "200" ] || guard_fail "pg-stub /__health 실패"
image_id="$(pod_field payment-service imageID)"
if [ -n "${EXPECT_IMAGE:-}" ]; then
    case "$image_id" in *"$EXPECT_IMAGE"*) ;; *) guard_fail "payment imageID '$image_id' 에 '$EXPECT_IMAGE' 가 없다" ;; esac
fi
stub_restarts_before="$(pod_field pg-stub restartCount)"
# lag 표본용 도구 Pod. 이미 있으면 그대로 쓴다. 준비되지 않으면 lag 이 모름으로만 남아 배수가 끝나지 않는다.
limited kubectl -n "$NS" apply -f loadtest/k8s/kafka-lag-probe.yml >/dev/null 2>&1 \
    && limited kubectl -n "$NS" wait --for=condition=Ready "$LAG_PROBE" --timeout=180s >/dev/null 2>&1 \
    || guard_fail "lag 표본용 도구 Pod(${LAG_PROBE})가 준비되지 않았다"
[ "$(stub_py "$STUB_DELETE")" = "cleared" ] || guard_fail "pg-stub 기록을 비우지 못했다"
echo "guard ok: TOSS_BASE_URL=$effective image=$image_id stub_restarts=$stub_restarts_before" > "$P-guard.txt"

# --- 부하 ------------------------------------------------------------------------------------------------
t0="$(date +%s)"
listener_snapshot "$P-listener-before.tsv"
printf 'epoch\tlag_total\n' > "$P-lag.tsv"
printf 'epoch\tgroup\ttopic\tpartition\tcurrent\tlog_end\tlag\n' > "$P-lag-partitions.tsv"
# 한 번의 describe 로 합계와 파티션별 행을 함께 남긴다(D-128 P2).
( while :; do
      now="$(date +%s)"; rows="$(lag_rows)"
      printf '%s\t%s\n' "$now" "$(printf '%s' "$rows" | awk -F'\t' 'NF == 6 {n++; s += $6} END {print (n ? s : "?")}')" >> "$P-lag.tsv"
      [ -n "$rows" ] && printf '%s\n' "$rows" | sed "s/^/${now}\t/" >> "$P-lag-partitions.tsv"
      sleep 5
  done ) &
lag_pid=$!
kill_pid=""
if [ -n "${POD_KILL_AT:-}" ]; then
    # k6 시작이 아니라 setup 끝(LOAD_START)부터 센다. 2026-12-19b R1 · R4 는 k6 시작부터 세어 setup(약 75초) 중에 지웠다.
    # 표지 없이 k6 가 끝나면 지우지 않고 그 사실만 남긴다.
    ( until grep -q LOAD_START "$P.k6.log" 2>/dev/null; do
          [ -e "$P.k6.done" ] && { printf 'LOAD_START 없음. 지우지 않았다\n' > "$P-podkill.tsv"; exit 0; }
          sleep 1
      done
      sleep "$POD_KILL_AT"
      printf '%s\t%s\n' "$(date +%s)" "$(kubectl -n "$NS" get pod -l app=payment-service -o name 2>/dev/null | tr '\n' ' ')" > "$P-podkill.tsv"
      kubectl -n "$NS" delete pod -l app=payment-service --wait=false >> "$P-podkill.tsv" 2>&1 ) &
    kill_pid=$!
fi
rm -f "$P.k6.done"
ssh_lg "$K6_CMD" > "$P.k6.log" 2>&1; k6_rc=$?
: > "$P.k6.done"
limited gcloud compute scp "$LOADGEN:$REMOTE_SUMMARY" "$P.json" --zone "$ZONE" --tunnel-through-iap --quiet >/dev/null 2>&1 \
    && python3 loadtest/scripts/k6-summary-strip.py "$P.json"
t1="$(date +%s)"
[ -n "$kill_pid" ] && wait "$kill_pid" 2>/dev/null
rm -f "$P.k6.done"
kill "$lag_pid" 2>/dev/null; wait "$lag_pid" 2>/dev/null
echo "[$RUN] k6 rc=$k6_rc $(grep -m1 '부하 판정:' "$P.k6.log" || echo '부하 판정 줄 없음')"

# --- 배수: outbox PENDING 0 · 전 group lag 0 · 승인/환불 원장 미종결 0 ----------------------------------------
printf 'epoch\toutbox_pending\tlag_total\topen_ledgers\n' > "$P-drain.tsv"
t_zero=""; t_full=""; aborted=0
while :; do
    now="$(date +%s)"; outbox="$(pending_outbox)"; lag="$(lag_total)"; open="$(open_approvals)"
    printf '%s\t%s\t%s\t%s\n' "$now" "$outbox" "$lag" "$open" >> "$P-drain.tsv"
    [ -z "$t_zero" ] && [ "$open" = "0" ] && t_zero="$now"
    if [ "$outbox" = "0" ] && [ "$lag" = "0" ] && [ "$open" = "0" ]; then t_full="$now"; break; fi
    if [ $((now - t1)) -gt "$DRAIN_LIMIT" ]; then aborted=1; break; fi
    sleep 2
done
listener_snapshot "$P-listener-after.tsv"
python3 -B loadtest/scripts/d128-listener.py "$P-listener-before.tsv" "$P-listener-after.tsv" > "$P-listener.tsv" 2>&1 \
    || echo "[$RUN] 경고: 리스너 집계 실패" >&2
printf 't0\tt1\tt_zero\tt_full\tk6_exit\taborted\n%s\t%s\t%s\t%s\t%s\t%s\n' "$t0" "$t1" "${t_zero:-}" "${t_full:-}" "$k6_rc" "$aborted" > "$P-times.tsv"

# --- 수집 -------------------------------------------------------------------------------------------------
stub_py "$STUB_GET" > "$P-ledger.json"
q_tsv peekcart_order "order_id\tstatus" "SELECT id AS order_id, status FROM orders" > "$P-orders.tsv"
q_tsv peekcart_order "order_id\treason\tstatus" "SELECT order_id, reason, status FROM order_compensations" > "$P-compensations.tsv"
q_tsv peekcart_payment "order_id\tstatus" "SELECT order_id, status FROM payments" > "$P-payments.tsv"
q_tsv peekcart_payment "order_id\tpayment_key\tstatus\tgeneration\tfailure_code\trequested_at\tresolved_at" "SELECT order_id, payment_key, status, generation, failure_code, requested_at, resolved_at FROM payment_approvals" > "$P-approvals.tsv"
q_tsv peekcart_payment "order_id\tstatus" "SELECT order_id, status FROM payment_refunds" > "$P-refunds.tsv"
q_tsv peekcart_product "order_id\tstatus" "SELECT order_id, status FROM stock_reservations" > "$P-reservations.tsv"
sql_file peekcart_product loadtest/sql/d002bc-verify.sql > "$P-stock-verify.txt"
kubectl -n "$NS" get pods -o wide > "$P-pods.txt" 2>&1
stub_restarts_after="$(pod_field pg-stub restartCount)"
for spec in backlog:payment_approval_backlog oldest:payment_approval_oldest_age_seconds; do
    curl -s --max-time 30 --get "$PROM_URL/api/v1/query_range" \
        --data-urlencode "query=max by (status) (${spec#*:}{application=\"payment-service\"})" \
        --data-urlencode "start=$t0" --data-urlencode "end=$(date +%s)" --data-urlencode "step=15" \
        > "$P-prom-${spec%%:*}.json" || { echo "[$RUN] 경고: Prometheus($PROM_URL) 조회 실패 — C1·C2 없음" >&2; rm -f "$P-prom-${spec%%:*}.json"; }
done
python3 - "$P-meta.json" <<PY
import json, sys
def num(v):
    return int(v) if str(v).isdigit() else None
before, after = num("$stub_restarts_before"), num("$stub_restarts_after")
json.dump({
    "stub_restart_count": (after - before) if before is not None and after is not None else 1,
    "pod_kill": bool("${POD_KILL_AT:-}"), "pod_kill_at": "${POD_KILL_AT:-}" or None,
    "k6_end_epoch": $t1, "backlog_zero_epoch": num("${t_zero:-}"),
    "image": "$IMAGE", "image_id": "$image_id", "mix": "$MIX", "rps": $RPS, "dur": "$DUR", "users": $USERS,
}, open(sys.argv[1], "w"), ensure_ascii=False, indent=2)
PY

python3 -B loadtest/scripts/d129-verify.py --prefix "$P" > "$P-verify.txt" 2>&1; verify_rc=$?
head -1 "$P-verify.txt" | sed "s/^/[$RUN] /"

# --- 초기화 ----------------------------------------------------------------------------------------------
reset_rc=0
{ sql_file peekcart_order loadtest/sql/d002bc-reset.sql || reset_rc=1
  sql_file peekcart_product loadtest/sql/d002bc-product-reset.sql || reset_rc=1
  sql_file peekcart_payment loadtest/sql/d129-payment-reset.sql || reset_rc=1
  [ "$(stub_py "$STUB_DELETE")" = "cleared" ] || reset_rc=1; } > "$P-reset.txt" 2>&1
disk_record after-reset

[ "$reset_rc" -ne 0 ] && { echo "[$RUN] 초기화 실패 — 다음 run 전에 DB 상태를 확인한다" >&2; exit 4; }
case "$verify_rc" in 3) exit 9 ;; 2) exit 8 ;; 1) exit 7 ;; esac
[ "$aborted" -eq 1 ] && { echo "[$RUN] 배수 제한 ${DRAIN_LIMIT}s 초과" >&2; exit 3; }
exit 0
