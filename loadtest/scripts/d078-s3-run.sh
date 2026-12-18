#!/usr/bin/env bash
# D-078·D-108 재측정 S3 run 1개 (docs/plans/D-108.md §3·§5). 무효 판정·재시도·설정 전환은 run 이 끝난 뒤
# 계획서의 사전 규칙대로 정한다. 2026-10-25 세션 스크립트(loadtest/reports/2026-10-25/session-scripts/s3-run.sh)를
# 옮기고 산출 경로·USERS·RPS·DUR 을 인자로 받게 했다.
#
#   SESSION_DIR=loadtest/reports/<날짜> CONFIG=c0 RUN=w2 PREV_RUN=w1 MODE=contend GW_IP=10.x.x.x bash loadtest/scripts/d078-s3-run.sh
#
# 필수: SESSION_DIR(저장소 기준 상대 경로 또는 절대 경로), CONFIG(c0·c1·c2·f), RUN, MODE(contend·spread), GW_IP
# 선택: USERS(기본 450), RPS(기본 170), DUR(기본 60s),
#       PREV_RUN(같은 디렉터리의 직전 워밍업 run. 주면 d078-warmup-check.py 의 수렴 판정을 찍는다),
#       DRY_RUN=1(산출 경로와 k6 명령만 찍고 아무것도 하지 않는다),
#       CALL_TIMEOUT(MySQL·Kafka 호출 1회 제한 초, 기본 300), DRAIN_LIMIT(배수 제한 초, 기본 900),
#       MIN_FREE_MIB(run 을 시작할 MySQL·Kafka 데이터 볼륨 최소 여유 MiB, 기본 1024),
#       J4=1(docs/plans/D-124.md §3.2 의 J4 원자료를 $P-j4.tsv 에 남긴다), J4_DELAY(k6 setup 길이 초, 기본 125 = USERS 450),
#       MYSQL_SAMPLE=1(d078-mysql-sampler.sh 를 k6 와 같이 띄워 부하 구간 MySQL 표본을 $P-mysql-sample.txt 에 남긴다),
#       RTT_AFTER(부하 중 왕복 표본을 setup 끝에서 몇 초 뒤에 잴지, 기본 30),
#       STOCK(재고 소진 run, docs/plans/D-131.md. 주면 부하 전에 전 상품 재고를 이 값으로 초기화하고, 정합성 검증에 같은 값을
#       넘기고, 주문별 원자료 $P-stockout-{product,order}.tsv 와 판정 $P-stockout.txt 를 남긴다. run 끝 초기화는 기본값으로 되돌린다)
#
# 순서: 디스크 여유 확인 -> product·order·payment Pod 원값(전, 리스너 타이머 포함) · CPU · DB 계정별 원값 · 왕복 표본
#       -> k6 (loadgen, 파티션별 lag 5초 표본은 배수 끝까지, 부하 중 왕복 표본) -> 배수(outbox PENDING 0 그리고 전 group lag 0, 2초 간격)
#       -> 원값(후)·차분 · 리스너별 레코드당 시간($P-listener.tsv) -> 지연 원자료 TSV -> 건수·정합성 -> 초기화 -> 디스크 기록 -> annotate.
# D-128 P4 판정(docs/plans/D-128.md §4)은 loadtest/scripts/d128-judge.py 가 이 원자료로 낸다.
# RUN 이 w 로 시작하면(워밍업) 같은 절차를 돌되 산출물을 warmup/ 에 두고 분석에 쓰지 않는다.
# 파일 이름과 형식은 2026-10-24·10-25 S3 원자료와 같다(drain.tsv 는 머리줄을 더했다).
# exit: 0 정상, 3 배수 제한 초과, 4 초기화 실패 또는 시간 초과(다음 run 전에 DB 상태를 확인한다),
#       5 데이터 볼륨 여유가 MIN_FREE_MIB 미만이거나 읽지 못함(부하를 걸기 전에 멈춘다),
#       6 lag 표본용 도구 Pod(loadtest/k8s/kafka-lag-probe.yml)가 준비되지 않음(부하를 걸기 전에 멈춘다),
#       7 Pod 의 역할 선택자와 노드 역할 라벨이 다르거나 없음(k8s/components/role-placement, 부하를 걸기 전에 멈춘다).
set -uo pipefail
ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
: "${SESSION_DIR:?}" "${CONFIG:?}" "${RUN:?}" "${MODE:?}" "${GW_IP:?}"
USERS="${USERS:-450}"
RPS="${RPS:-170}"
DUR="${DUR:-60s}"
NS=peekcart
LOADGEN=peekcart-d078-loadgen
ZONE=asia-northeast3-a
DRAIN_LIMIT="${DRAIN_LIMIT:-900}"   # 지난 계획 §5: 한 run 의 배수가 15분을 넘으면 S3 를 접는다
# 디스크가 가득 차면 MySQL 이 binlog 공간을 기다리며 응답하지 않는다. 제한이 없으면 run 이 알림 없이 멈춘다
# (2026-10-26 초기화에서 53분). 끊는 것은 로컬 kubectl 이고, 서버 쪽 쿼리는 계속될 수 있다.
CALL_TIMEOUT="${CALL_TIMEOUT:-300}"
# run 당 증가는 MySQL 83~123MiB(2026-10-25, binlog 73%)였다. Kafka 는 아직 잰 적이 없어 run 마다 disk.tsv 에 남긴다(D-114).
MIN_FREE_MIB="${MIN_FREE_MIB:-1024}"
J4="${J4:-0}"
J4_DELAY="${J4_DELAY:-125}"
MYSQL_SAMPLE="${MYSQL_SAMPLE:-0}"
RTT_AFTER="${RTT_AFTER:-30}"
STOCK="${STOCK:-}"
case "$STOCK" in
  '') ;;
  0*|*[!0-9]*) echo "STOCK 은 양의 정수여야 한다: $STOCK" >&2; exit 1 ;;
esac
case "$SESSION_DIR" in /*) BASE="$SESSION_DIR" ;; *) BASE="$ROOT/$SESSION_DIR" ;; esac
OUT="$BASE/s3/$CONFIG"
case "$RUN" in w*) OUT="$OUT/warmup" ;; esac
P="$OUT/$RUN"
REMOTE_SUMMARY="/tmp/${CONFIG}-${RUN}.json"
K6_CMD="cd /tmp && k6 run --summary-export=${REMOTE_SUMMARY} -e GW=http://${GW_IP}:8080 -e PRODUCT_IDS=\"\$(cat /tmp/product-ids.txt)\" -e USERS=${USERS} -e RPS=${RPS} -e DUR=${DUR} -e MODE=${MODE} /tmp/d002bc-contention.js"
if [ "${DRY_RUN:-0}" = 1 ]; then
  printf 'OUT=%s\n%s\n' "$P" "$K6_CMD"
  [ "$J4" = 1 ] && printf 'J4 스냅샷 -> %s-j4.tsv: load_start(t0+%ss) load_end(t1) alone_start(t1+5s) full(t_full)\n' "$P" "$J4_DELAY"
  [ -n "$STOCK" ] && printf '재고 소진 run: 부하 전 재고 %s -> %s-stockout.txt\n' "$STOCK" "$P"
  exit 0
fi
mkdir -p "$OUT"
GRAFANA_URL=http://localhost:3000
GRAFANA_AUTH=admin:admin

# macOS 에 timeout 이 없어 perl alarm 으로 끊는다(시간 초과면 exit 142).
limited() { perl -e 'alarm shift; exec @ARGV' "$CALL_TIMEOUT" "$@"; }
ssh_lg() { gcloud compute ssh "$LOADGEN" --zone "$ZONE" --tunnel-through-iap --quiet --command "$1"; }
q() { local db="$1"; shift; limited kubectl -n "$NS" exec -i deploy/mysql -- mysql -N -B -u"$db" -p"$db" "$db" -e "$*" 2>/dev/null; }
# 네 번째 인자는 파일보다 먼저 같은 세션에 보낼 문장이다. SQL 파일의 사용자 변수(@stock · @initial_stock)를 여기서 정한다.
sql_file() {
  local db="$1" f="$2" flags="${3:-}" pre="${4:-}"
  { [ -z "$pre" ] || printf '%s\n' "$pre"; cat "$f"; } \
    | limited kubectl -n "$NS" exec -i deploy/mysql -- mysql $flags -u"$db" -p"$db" "$db" 2>/dev/null
}
# 재고 소진 run(STOCK)이면 검증 · 원자료 SQL 에 넘길 초기 재고. 없으면 SQL 기본값(100,000)이다.
STOCK_VAR=""
[ -n "$STOCK" ] && STOCK_VAR="SET @initial_stock = ${STOCK};"

prom_snapshot() {
  : > "$1"
  for svc in product-service order-service payment-service; do
    for pod in $(kubectl -n "$NS" get pod -l "app=$svc" --field-selector=status.phase=Running -o jsonpath='{.items[*].metadata.name}'); do
      uid=$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.metadata.uid}')
      kubectl -n "$NS" exec "$pod" -- curl -s localhost:8080/actuator/prometheus 2>/dev/null \
        | grep -E '^(kafka_listener_delivery_failed_total|kafka_listener_recovered_total|saga_reservation_result_total|executor_active_threads|executor_queued_tasks|executor_pool_size_threads|spring_kafka_listener_seconds_count|spring_kafka_listener_seconds_sum|process_start_time_seconds)\{' \
        | awk -v s="$svc" -v p="$pod" -v u="$uid" '{print s "\t" p "\t" u "\t" $0}' >> "$1"
    done
  done
}

# 명령이 실패하거나 파티션 줄이 하나도 없으면 0 이 아니라 '?'(모름)다. 빈 출력을 0 으로 읽어 배수 완료로
# 오판한 일이 있다(2026-10-26 session-issues 3). 배수 루프는 0 일 때만 끝나므로 '?' 이면 계속 기다린다.
lag_total() {
  lag_rows | awk -F'\t' '{n++; l += $6} END { if (n) print l + 0; else print "?" }'
}

# 파티션별 lag 행: group topic partition current log_end lag host (D-128 P2). current 가 '-' 면 아직 커밋이 없어 log_end 전체가
# 밀린 양이다. host 는 그 파티션을 할당받은 consumer 의 IP 이고 할당이 없으면 '-' 다. Pod IP 로 파티션을 Pod 에 잇는다(D-128 P4).
# 명령이 실패하면 아무 줄도 내지 않는다 — 부르는 쪽이 0 이 아니라 모름으로 읽는다.
# 조회는 브로커 컨테이너가 아니라 측정 격리 노드의 도구 Pod 에서 한다(loadtest/k8s/kafka-lag-probe.yml). 브로커 안에서 돌리면
# 표본마다 뜨는 JVM 이 브로커의 CPU 한도를 나눠 써서 표본 간격이 13~25초로 늘고 브로커도 스로틀된다(2026-12-15 세션 w1).
LAG_PROBE=pod/kafka-lag-probe
lag_rows() {
  local out
  out=$(limited kubectl -n "$NS" exec "$LAG_PROBE" -- /opt/kafka/bin/kafka-consumer-groups.sh \
      --bootstrap-server kafka:29092 --describe --all-groups 2>/dev/null) || return 0
  printf '%s\n' "$out" \
    | awk 'BEGIN { OFS = "\t" } $1 != "GROUP" && NF >= 6 && $3 ~ /^[0-9]+$/ && $5 ~ /^[0-9]+$/ {
             host = (NF >= 8 ? $8 : "-"); sub(/^\//, "", host)
             print $1, $2, $3, $4, $5, ($4 ~ /^[0-9]+$/ ? $5 - $4 : $5), host
           }'
}

# 데이터 볼륨의 사용·여유(MiB)를 disk.tsv 에 한 줄씩 남긴다. 읽지 못하면 '?' 다.
disk_record() {
  local stage="$1" deploy path out used avail
  for deploy in mysql:/var/lib/mysql kafka:/var/lib/kafka/data; do
    path="${deploy#*:}"; deploy="${deploy%%:*}"
    out=$(limited kubectl -n "$NS" exec "deploy/$deploy" -- df -Pm "$path" 2>/dev/null) || out=""
    used=$(printf '%s\n' "$out" | awk 'NR == 2 && $3 ~ /^[0-9]+$/ { print $3 }')
    avail=$(printf '%s\n' "$out" | awk 'NR == 2 && $4 ~ /^[0-9]+$/ { print $4 }')
    printf '%s\t%s\t%s\t%s\t%s\n' "$stage" "$deploy" "$path" "${used:-?}" "${avail:-?}" >> "$P-disk.tsv"
  done
}

# 부하 중 재시작(docs/plans/D-124.md §3.2): Pod 별 restartCount 와 마지막 종료 사유. 읽지 못하면 '?'.
pods_record() {
  local out
  out=$(limited kubectl -n "$NS" get pod -o custom-columns='NAME:.metadata.name,UID:.metadata.uid,NODE:.spec.nodeName,IP:.status.podIP,RESTARTS:.status.containerStatuses[*].restartCount,LAST_REASON:.status.containerStatuses[*].lastState.terminated.reason' 2>/dev/null) || out="?"
  printf '## %s %s\n%s\n' "$1" "$(date +%s)" "$out" >> "$P-pods.txt"
}

# product · order · payment · mysql · kafka Pod 의 cgroup CPU 원값(D-128 P4). 같은 run 에서 Pod 마다 처리 속도가 다른 이유가
# CPU 제한(throttled)인지, 노드 배치인지, MySQL · 브로커의 CPU 인지 가른다. psi_some_usec 는 cpu.pressure 의 some total 이다:
# 실행 가능한데 CPU 를 받지 못한 시간이라 제한(quota)이 아닌 노드 경합도 잡는다. 읽지 못한 값은 '?' 다.
# 차분은 run 앞뒤 같은 UID 끼리만 의미가 있다. gateway · user 는 sync 노드의 부하 구간 합을 내려고 뜬다(ADR-0054, d128-judge.py 노드).
cpu_snapshot() {
  local stage="$1" svc pod uid node stat
  [ -f "$P-cpu.tsv" ] || printf 'stage\tepoch\tservice\tpod\tuid\tnode\tusage_usec\tthrottled_usec\tnr_periods\tnr_throttled\tpsi_some_usec\n' > "$P-cpu.tsv"
  for svc in product-service order-service payment-service mysql kafka gateway user-service; do
    for pod in $(kubectl -n "$NS" get pod -l "app=$svc" --field-selector=status.phase=Running -o jsonpath='{.items[*].metadata.name}' 2>/dev/null); do
      uid=$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.metadata.uid}' 2>/dev/null)
      node=$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.spec.nodeName}' 2>/dev/null)
      stat=$(limited kubectl -n "$NS" exec "$pod" -- cat /sys/fs/cgroup/cpu.stat /sys/fs/cgroup/cpu.pressure 2>/dev/null \
        | awk '$1 == "some" { for (i = 2; i <= NF; i++) if ($i ~ /^total=[0-9]+$/) v["psi_some_usec"] = substr($i, 7); next }
               $1 == "full" { next }
               {v[$1] = $2} END {
                 n = split("usage_usec throttled_usec nr_periods nr_throttled psi_some_usec", k, " ")
                 for (i = 1; i <= n; i++) printf "%s%s", (i > 1 ? "\t" : ""), ((k[i] in v) ? v[k[i]] : "?")
               }')
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$1" "$(date +%s)" "$svc" "$pod" "${uid:-?}" "${node:-?}" \
        "${stat:-?	?	?	?	?}" >> "$P-cpu.tsv"
    done
  done
}

# 계정(user@Pod IP)별 문장 수 · 서버 시간 · 잠금 시간과 redo · binlog 파일의 sync 수 · 시간(D-128 P4). run 앞뒤 차분으로
# 레코드당 DB 서버 시간과 그 안의 커밋(fsync) · 잠금 몫을 낸다. MySQL 8.0.28 부터 lock_time 에 행 잠금 대기가 들어간다.
# 파일 행의 count · timer 는 COUNT_MISC · SUM_TIMER_MISC(sync 포함)다. 서비스 계정은 performance_schema 권한이 없어 root 로 읽는다.
# 읽지 못하면 그 단계에 '?' 한 줄을 남긴다(0 이 아니라 모름).
PS_SQL="SELECT 'stmt', USER, HOST, EVENT_NAME, COUNT_STAR, SUM_TIMER_WAIT, SUM_LOCK_TIME
  FROM performance_schema.events_statements_summary_by_account_by_event_name
  WHERE USER IN ('peekcart_product', 'peekcart_order', 'peekcart_payment') AND COUNT_STAR > 0
UNION ALL
SELECT 'file', '-', '-', EVENT_NAME, COUNT_MISC, SUM_TIMER_MISC, 0
  FROM performance_schema.file_summary_by_event_name
  WHERE EVENT_NAME IN ('wait/io/file/innodb/innodb_log_file', 'wait/io/file/sql/binlog')"
ps_snapshot() {
  local rows
  [ -f "$P-ps.tsv" ] || printf 'stage\tepoch\tkind\tuser\thost\tevent\tcount\ttimer_ps\tlock_ps\n' > "$P-ps.tsv"
  rows=$(limited kubectl -n "$NS" exec -i deploy/mysql -- mysql -N -B -uroot -ppeekcart -e "$PS_SQL" 2>/dev/null \
    | awk -F'\t' 'NF == 7 && $5 ~ /^[0-9]+$/ && $6 ~ /^[0-9]+$/ && $7 ~ /^[0-9]+$/')
  [ -n "$rows" ] || rows=$'?\t?\t?\t?\t?\t?\t?'
  printf '%s\n' "$rows" | sed "s/^/${1}\t$(date +%s)\t/" >> "$P-ps.tsv"
}

# Pod 에서 MySQL · 브로커 Service(ClusterIP)로 TCP 연결을 20회씩 맺고 걸린 시간(µs)을 남긴다(D-128 P4 네트워크 왕복). 앱이
# Service 이름(mysql:3306, kafka:29092)으로 붙으므로 같은 경로를 잰다. 이름 조회는 앱이 연결을 재사용해 왕복마다 일어나지 않으므로
# IP 로 붙어 뺀다. 연결만 맺고 바로 닫는다. MySQL 이미지가 skip-name-resolve · skip-host-cache 라 끊긴 연결이 max_connect_errors
# 차단으로 쌓이지 않는다. 연결하지 못한 표본은 '?' 다.
RTT_SH='for t in "$@"; do a=${t#*=}; h=${a%:*}; p=${a##*:}; for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  s=$EPOCHREALTIME; if exec 3<>"/dev/tcp/$h/$p"; then e=$EPOCHREALTIME; exec 3>&-; echo "$t $(( ${e/./} - ${s/./} ))"; else echo "$t ?"; fi
done; done 2>/dev/null'
rtt_snapshot() {
  local stage="$1" epoch mysql_ip kafka_ip svc pod out rows=""
  epoch=$(date +%s)
  [ -f "$P-rtt.tsv" ] || printf 'stage\tepoch\tservice\tpod\ttarget\tusec\n' > "$P-rtt.tsv"
  mysql_ip=$(kubectl -n "$NS" get svc mysql -o jsonpath='{.spec.clusterIP}' 2>/dev/null)
  kafka_ip=$(kubectl -n "$NS" get svc kafka -o jsonpath='{.spec.clusterIP}' 2>/dev/null)
  for svc in product-service order-service payment-service; do
    for pod in $(kubectl -n "$NS" get pod -l "app=$svc" --field-selector=status.phase=Running -o jsonpath='{.items[*].metadata.name}' 2>/dev/null); do
      out=$(limited kubectl -n "$NS" exec "$pod" -- bash -c "$RTT_SH" _ "mysql=${mysql_ip:-?}:3306" "kafka=${kafka_ip:-?}:29092" 2>/dev/null \
        | awk '$1 ~ /^(mysql|kafka)=/ && ($2 ~ /^[0-9]+$/ || $2 == "?") { sub(/=.*/, "", $1); print $1 "\t" $2 }')
      [ -n "$out" ] || out=$'mysql\t?\nkafka\t?'
      rows+=$(printf '%s\n' "$out" | sed "s/^/${stage}\t${epoch}\t${svc}\t${pod}\t/")$'\n'
    done
  done
  printf '%s' "$rows" >> "$P-rtt.tsv"
}

# J4 원자료 한 시점(docs/plans/D-124.md §3.2). order Pod 마다 한 줄이다: Hikari 점유 타이머의 합(초)과 수, 발행 성공 수.
# 같은 줄에 그 시점의 orders 행 수와 peekcart_order 계정의 서버 문장 수 · 시간 합(performance_schema, 피코초)을 붙인다.
# 서비스 계정은 performance_schema 권한이 없어 root 로 읽는다(d078-mysql-sampler.sh 와 같은 비밀번호).
# 읽지 못한 값은 '?' 다. Running Pod 가 없으면 pod 칸이 '?' 인 줄을 남긴다. 백그라운드에서 끊겨도 반쪽 줄이 남지 않게
# 줄을 다 모은 뒤 한 번에 쓴다.
j4_snapshot() {
  local stage="$1" epoch orders ps pods pod uid metrics rows=""
  epoch=$(date +%s)
  orders=$(q peekcart_order "SELECT COUNT(*) FROM orders")
  case "$orders" in ''|*[!0-9]*) orders='?' ;; esac
  ps=$(limited kubectl -n "$NS" exec -i deploy/mysql -- mysql -N -B -uroot -ppeekcart -e \
    "SELECT SUM(COUNT_STAR), SUM(SUM_TIMER_WAIT) FROM performance_schema.events_statements_summary_by_user_by_event_name WHERE USER = 'peekcart_order'" 2>/dev/null)
  ps=$(printf '%s\n' "$ps" | awk -F'\t' 'NR == 1 && NF == 2 && $1 ~ /^[0-9]+$/ && $2 ~ /^[0-9]+$/ { print $1 "\t" $2 }')
  [ -n "$ps" ] || ps=$'?\t?'
  pods=$(limited kubectl -n "$NS" get pod -l app=order-service --field-selector=status.phase=Running \
    -o jsonpath='{.items[*].metadata.name}' 2>/dev/null) || pods=""
  [ -n "$pods" ] || rows="${stage}"$'\t'"${epoch}"$'\t'"${MODE}"$'\t?\t?\t?\t?\t?\t'"${orders}"$'\t'"${ps}"$'\n'
  for pod in $pods; do
    uid=$(limited kubectl -n "$NS" get pod "$pod" -o jsonpath='{.metadata.uid}' 2>/dev/null) || uid=""
    metrics=$(limited kubectl -n "$NS" exec "$pod" -- curl -s localhost:8080/actuator/prometheus 2>/dev/null | python3 -I -c '
import math
import re
import sys

lines = sys.stdin.read().splitlines()

def total(name, label=None):
    found, value = False, 0.0
    for line in lines:
        if not line.startswith((name + "{", name + " ")):
            continue
        labels, _, sample = line.rpartition("}") if "{" in line else ("", "", line[len(name):])
        if label and not re.search(r"[{,]" + label + r"(?:,|$)", labels):
            continue
        fields = sample.split()
        try:
            number = float(fields[0]) if len(fields) == 1 else math.nan
        except ValueError:
            number = math.nan
        if not math.isfinite(number) or number < 0:
            return "?"
        found, value = True, value + number
    return repr(value) if found else "?"

print(total("hikaricp_connections_usage_seconds_sum"), total("hikaricp_connections_usage_seconds_count"),
      total("outbox_publish_seconds_count", "result=\"success\""), sep="\t")
')
    [ -n "$metrics" ] || metrics=$'?\t?\t?'
    rows+="${stage}"$'\t'"${epoch}"$'\t'"${MODE}"$'\t'"${pod}"$'\t'"${uid:-?}"$'\t'"${metrics}"$'\t'"${orders}"$'\t'"${ps}"$'\n'
  done
  printf '%s' "$rows" >> "$P-j4.tsv"
}
sleep_until() { local d=$(( $1 - $(date +%s) )); [ "$d" -gt 0 ] && sleep "$d"; return 0; }

echo "=== S3 $CONFIG $RUN ($MODE, USERS=$USERS RPS=$RPS DUR=$DUR) 시작 $(date -u +%FT%TZ) ==="
# 디스크가 가득 차면 run 중간에 커밋이 멈추고 초기화도 끝나지 않는다(2026-10-26 session-issues 1·2).
# 부하를 걸기 전에 여유를 본다. 읽지 못한 값도 통과시키지 않는다.
printf 'stage\tdeploy\tpath\tused_mib\tavail_mib\n' > "$P-disk.tsv"
disk_record before
low=$(awk -F'\t' -v min="$MIN_FREE_MIB" 'NR > 1 && ($5 !~ /^[0-9]+$/ || $5 + 0 < min) { print $2 "=" $5 "MiB" }' "$P-disk.tsv" | tr '\n' ' ')
if [ -n "$low" ]; then
  echo "  !! 데이터 볼륨 여유가 ${MIN_FREE_MIB}MiB 미만이거나 읽지 못했다: ${low}(부하를 걸지 않고 멈춘다)"
  exit 5
fi
# 재고 소진 run(D-131): 직전 run 끝 초기화가 기본값으로 되돌렸으므로 부하 전에 STOCK 으로 다시 초기화한다.
# 결과의 최소 재고가 STOCK 이 아니면 부하를 걸지 않는다. 다른 재고로 돈 run 은 판정 기준과 맞지 않는다.
if [ -n "$STOCK" ]; then
  start_stock=$(sql_file peekcart_product loadtest/sql/d002bc-product-reset.sql -N "SET @stock = ${STOCK};" | tee "$P-stock-start.txt" \
    | awk -F'\t' 'NF == 3 { print $2 }')
  if [ "$start_stock" != "$STOCK" ]; then
    echo "  !! 부하 전 재고 설정 실패: 최소 재고 '${start_stock:-?}' ≠ STOCK ${STOCK}(부하를 걸지 않고 멈춘다)"
    exit 4
  fi
fi
# 역할별 배치(k8s/components/role-placement, D-128 §4.3): Pod 마다 역할 선택자가 있고 그 노드의 역할 라벨과 같아야 한다.
# 선택자가 없으면 스케줄러가 한 노드에 몰 수 있어(2026-12-15 세션, 노드 CPU 포화로 목표 부하 미달) 부하 전에 멈춘다.
placement=$( { limited kubectl -n "$NS" get node -o jsonpath='{range .items[*]}{"node\t"}{.metadata.name}{"\t"}{.metadata.labels.peekcart\.io/role}{"\n"}{end}' \
  && limited kubectl -n "$NS" get pod -o jsonpath='{range .items[*]}{"pod\t"}{.metadata.name}{"\t"}{.spec.nodeSelector.peekcart\.io/role}{"\t"}{.spec.nodeName}{"\n"}{end}'; } 2>/dev/null) \
  || placement="읽지 못함"
bad=$(printf '%s\n' "$placement" | awk -F'\t' '
  $1 == "node" { role[$2] = $3; next }
  $1 == "pod" { pods++; if ($3 == "" || role[$4] != $3) print $2 "(선택자 " ($3 == "" ? "없음" : $3) ", 노드 " ($4 == "" ? "미배치" : $4 "=" (role[$4] == "" ? "라벨 없음" : role[$4])) ")" }
  $1 != "node" && $1 != "pod" { print "배치를 읽지 못함" }
  END { if (!pods) print "Pod 없음" }' | tr '\n' ' ')
if [ -n "$bad" ]; then
  echo "  !! 역할 배치가 맞지 않는다: ${bad}(부하를 걸지 않고 멈춘다)"
  exit 7
fi
# lag 표본용 도구 Pod. 이미 있으면 그대로 쓴다. 준비되지 않으면 lag 이 모름으로만 남아 배수가 끝나지 않으므로 부하 전에 멈춘다.
if ! { limited kubectl -n "$NS" apply -f loadtest/k8s/kafka-lag-probe.yml >/dev/null \
       && limited kubectl -n "$NS" wait --for=condition=Ready "$LAG_PROBE" --timeout=180s >/dev/null; }; then
  echo "  !! lag 표본용 도구 Pod(${LAG_PROBE})가 준비되지 않았다(부하를 걸지 않고 멈춘다)"
  exit 6
fi
: > "$P-pods.txt"
pods_record before
prom_snapshot "$P-prom-before.tsv"
cpu_snapshot before
ps_snapshot before
rtt_snapshot before

t0=$(date +%s)
# k6 와 배수 동안 5초마다 파티션별 lag 원자료를 남긴다(D-128 P2). 어느 group · 파티션이 밀리는지 run 원자료로 가른다.
# 배수 끝까지 잇는 것은 리스너 · DB 시간 차분과 같은 구간에서 Pod 별 레코드당 주기를 내기 위해서다(D-128 P4).
printf 'epoch\tgroup\ttopic\tpartition\tcurrent\tlog_end\tlag\thost\n' > "$P-lag-partitions.tsv"
# 조회 시간을 빼고 쉬어 표본 시작이 5초마다 오게 한다. 조회가 5초를 넘으면 그 표본은 바로 이어 뜬다.
( while :; do now=$(date +%s); lag_rows | sed "s/^/${now}\t/" >> "$P-lag-partitions.tsv"; sleep_until $((now + 5)); done ) &
lag_pid=$!
j4_pid=""
if [ "$J4" = 1 ]; then
  printf 'stage\tepoch\tmode\tpod\tuid\thikari_usage_sum_s\thikari_usage_count\tpublish_success\torders\tps_statements\tps_timer_ps\n' > "$P-j4.tsv"
  ( sleep "$J4_DELAY"; j4_snapshot load_start ) &
  j4_pid=$!
fi
# 부하 중 왕복 표본(D-128 P4). setup 이 끝나고 RTT_AFTER 초 뒤, 60초 부하의 가운데쯤에 잰다.
( sleep $((J4_DELAY + RTT_AFTER)); rtt_snapshot load ) &
rtt_pid=$!
# 부하 구간 cgroup CPU(D-132 P4). run 앞뒤 차분은 배수 구간까지 섞여 부하 중 CPU 압력(PSI)을 가르지 못한다. J4 와 같은 두
# 시점(setup 이 끝난 때, k6 가 끝난 때)에 떠서 Pod 마다 부하 구간의 사용 · 스로틀 · PSI 를 낸다.
( sleep "$J4_DELAY"; cpu_snapshot load_start ) &
cpu_pid=$!
# MySQL 진단 표본(D-128 P4 판정 run). 손으로 따로 띄우면 앞의 원값 수집 시간만큼 부하 구간과 어긋나므로 k6 와 같이 띄운다.
sampler_pid=""
if [ "$MYSQL_SAMPLE" = 1 ]; then
  OUT="$P-mysql-sample.txt" DELAY="$J4_DELAY" bash loadtest/scripts/d078-mysql-sampler.sh > /dev/null 2>&1 &
  sampler_pid=$!
fi
ssh_lg "$K6_CMD" > "$P.k6.log" 2>&1
rc=$?
t1=$(date +%s)
# k6 가 그 시점 전에 끝났으면 부하 중 표본이 아니다. 재지 않는다(판정 스크립트가 모름으로 읽는다).
[ "$t1" -lt $((t0 + J4_DELAY + RTT_AFTER)) ] && kill "$rtt_pid" 2>/dev/null
[ -n "$sampler_pid" ] && [ "$t1" -lt $((t0 + J4_DELAY)) ] && kill "$sampler_pid" 2>/dev/null
# k6 가 setup 안에 끝났으면 부하 구간이 없다. load_start · load_end 를 재지 않는다. load_end 는 배수 루프와 나란히 잰다.
if [ "$t1" -lt $((t0 + J4_DELAY)) ]; then
  kill "$cpu_pid" 2>/dev/null; wait "$cpu_pid" 2>/dev/null; cpu_pid=""
else
  wait "$cpu_pid" 2>/dev/null
  ( cpu_snapshot load_end ) &
  cpu_pid=$!
fi
if [ -n "$j4_pid" ]; then
  # k6 가 setup 안에 끝났으면 부하 구간이 없다. load_start 를 재지 않는다(d124-j4.py 가 구간 누락으로 미판정한다).
  [ "$t1" -lt $((t0 + J4_DELAY)) ] && kill "$j4_pid" 2>/dev/null
  wait "$j4_pid" 2>/dev/null
  # t1 과 t1 + 5초는 배수 루프와 나란히 잰다. 앞에서 재면 t_outbox0 이 스냅샷 시간만큼 늦게 찍힌다.
  ( j4_snapshot load_end; sleep_until $((t1 + 5)); j4_snapshot alone_start ) &
  j4_pid=$!
fi
gcloud compute scp "$LOADGEN:${REMOTE_SUMMARY}" "$P.json" --zone "$ZONE" --tunnel-through-iap --quiet >/dev/null 2>&1 \
  && python3 loadtest/scripts/k6-summary-strip.py "$P.json" \
  || echo "  !! 요약 JSON 회수 · 토큰 제거 실패"
verdict=$(grep -m1 -E '부하 판정' "$P.k6.log" | sed -E 's/^[[:space:]]+//')
echo "  k6 exit=$rc  ${verdict:-부하 판정 줄 없음}"
if [ -n "${PREV_RUN:-}" ]; then
  python3 loadtest/scripts/d078-warmup-check.py "$OUT/${PREV_RUN}.json" "$P.json" | tee "$P-warmup.txt"
fi

printf 'epoch\torder_pending\tproduct_pending\n' > "$P-drain.tsv"
t_outbox0=""; t_full=""; aborted=""
while :; do
  now=$(date +%s)
  o=$(q peekcart_order "SELECT COUNT(*) FROM outbox_events WHERE status='PENDING'")
  p=$(q peekcart_product "SELECT COUNT(*) FROM outbox_events WHERE status='PENDING'")
  printf '%s\t%s\t%s\n' "$now" "${o:-?}" "${p:-?}" >> "$P-drain.tsv"
  if [ "$o" = "0" ] && [ "$p" = "0" ]; then
    [ -z "$t_outbox0" ] && t_outbox0=$now
    if [ "$(lag_total)" = "0" ]; then t_full=$(date +%s); break; fi
  fi
  if [ $((now - t1)) -gt "$DRAIN_LIMIT" ]; then aborted=1; echo "  !! 배수가 ${DRAIN_LIMIT}초를 넘었다 (계획 §5: S3 를 접는다)"; break; fi
  sleep 2
done
kill "$lag_pid" 2>/dev/null; wait "$lag_pid" 2>/dev/null
printf 't0\t%s\nt1\t%s\nt_outbox0\t%s\nt_full\t%s\nk6_exit\t%s\n' "$t0" "$t1" "${t_outbox0:--}" "${t_full:--}" "$rc" > "$P-times.tsv"
if [ -n "$t_outbox0" ]; then outbox_wait="$((t_outbox0 - t1))초"; else outbox_wait="미도달"; fi
echo "  배수: outbox 0 까지 ${outbox_wait}, lag 0 까지 ${t_full:+$((t_full - t1))초}${aborted:+중단}"
if [ -n "$j4_pid" ]; then
  wait "$j4_pid" 2>/dev/null
  if [ -n "$t_full" ]; then j4_snapshot full; else j4_snapshot drain_aborted; fi
fi
wait "$rtt_pid" 2>/dev/null
[ -n "$cpu_pid" ] && wait "$cpu_pid" 2>/dev/null
[ -n "$sampler_pid" ] && wait "$sampler_pid" 2>/dev/null

prom_snapshot "$P-prom-after.tsv"
cpu_snapshot after
ps_snapshot after
pods_record after
# 리스너별 레코드 수와 레코드당 평균 처리 시간(D-128 P2). Pod 가 바뀌었으면 '?' 로 남는다.
python3 -B loadtest/scripts/d128-listener.py "$P-prom-before.tsv" "$P-prom-after.tsv" > "$P-listener.tsv" \
  || echo "  !! 리스너 집계 실패"
python3 -I - "$P-prom-before.tsv" "$P-prom-after.tsv" > "$P-prom-delta.tsv" <<'PY'
import collections
import sys

def load(path):
    values, uids = collections.defaultdict(float), set()
    for line in open(path, encoding="utf-8"):
        svc, pod, uid, rest = line.rstrip("\n").split("\t", 3)
        metric, value = rest.rsplit(" ", 1)
        uids.add(uid)
        if metric.split("{", 1)[0].endswith("_total"):
            values[(svc, metric)] += float(value)
    return values, uids

before, uids_before = load(sys.argv[1])
after, uids_after = load(sys.argv[2])
if uids_before != uids_after:
    print("# Pod 가 바뀌었다: 차분을 쓰지 않는다")
for key in sorted(set(before) | set(after)):
    delta = after.get(key, 0.0) - before.get(key, 0.0)
    if delta:
        print(f"{delta:g}\t{key[0]}\t{key[1]}")
PY

sql_file peekcart_order loadtest/sql/d078-saga-latency.sql -B > "$P-saga.tsv"
sql_file peekcart_order loadtest/sql/d078-outbox-latency.sql -B > "$P-outbox-order.tsv"
sql_file peekcart_product loadtest/sql/d078-outbox-latency.sql -B > "$P-outbox-product.tsv"
{
  echo "## orders by status";  q peekcart_order "SELECT status, COUNT(*) FROM orders GROUP BY status ORDER BY status"
  echo "## order outbox";      q peekcart_order "SELECT event_type, status, COUNT(*) FROM outbox_events GROUP BY event_type, status ORDER BY 1, 2"
  echo "## product outbox";    q peekcart_product "SELECT event_type, status, COUNT(*) FROM outbox_events GROUP BY event_type, status ORDER BY 1, 2"
  echo "## dlq order";         q peekcart_order "SELECT COUNT(*) FROM dead_letter_records"
  echo "## dlq product";       q peekcart_product "SELECT COUNT(*) FROM dead_letter_records"
  # D-124 §3.2 D-078 ⑤: 초기화가 DLQ 를 지우기 전에 사유별 건수를 남긴다.
  echo "## dlq order by exception_type"
  q peekcart_order "SELECT COALESCE(exception_type, '-'), COUNT(*) FROM dead_letter_records GROUP BY 1 ORDER BY 2 DESC, 1"
  echo "## dlq product by exception_type"
  q peekcart_product "SELECT COALESCE(exception_type, '-'), COUNT(*) FROM dead_letter_records GROUP BY 1 ORDER BY 2 DESC, 1"
  # (2026-12-08 세션 중 추가) exception_type 은 래퍼(ListenerExecutionFailedException)만 남아 사유를 가르지 못한다.
  # 원인은 exception_message 에 있으므로 숫자를 # 로 바꾼 앞 300자로 묶어 같이 남긴다.
  echo "## dlq order by exception_message"
  q peekcart_order "SELECT REGEXP_REPLACE(REPLACE(LEFT(COALESCE(exception_message, '-'), 300), '\n', ' '), '[0-9]+', '#'), COUNT(*) FROM dead_letter_records GROUP BY 1 ORDER BY 2 DESC, 1"
  echo "## dlq product by exception_message"
  q peekcart_product "SELECT REGEXP_REPLACE(REPLACE(LEFT(COALESCE(exception_message, '-'), 300), '\n', ' '), '[0-9]+', '#'), COUNT(*) FROM dead_letter_records GROUP BY 1 ORDER BY 2 DESC, 1"
} > "$P-counts.txt"
sql_file peekcart_product loadtest/sql/d002bc-verify.sql "" "$STOCK_VAR" > "$P-verify.txt"
# 재고 소진 run(D-131): 초기화가 지우기 전에 주문별 원장 · 주문 상태를 남기고 판정한다. 판정 실패는 run 종료 코드에 넣지 않는다.
if [ -n "$STOCK" ]; then
  sql_file peekcart_product loadtest/sql/d131-stockout-product.sql -N "$STOCK_VAR" > "$P-stockout-product.tsv"
  sql_file peekcart_order loadtest/sql/d131-stockout-order.sql -N > "$P-stockout-order.tsv"
  python3 -B loadtest/scripts/d131-stockout.py "$P" > "$P-stockout.txt"
  echo "exit $?" >> "$P-stockout.txt"
fi

reset_rc=0
{ sql_file peekcart_order loadtest/sql/d002bc-reset.sql || reset_rc=$?
  sql_file peekcart_product loadtest/sql/d002bc-product-reset.sql || reset_rc=$?; } > "$P-reset.txt"
[ "$reset_rc" = 0 ] || echo "  !! 초기화 실패(exit $reset_rc, 142 는 ${CALL_TIMEOUT}초 초과). 다음 run 전에 DB 상태를 확인한다"
# 초기화 DELETE 도 binlog 를 쓰므로 초기화 뒤에 잰다. before 와의 차이가 이 run 이 남긴 증가분이다.
disk_record after-reset

GRAFANA_URL="$GRAFANA_URL" GRAFANA_AUTH="$GRAFANA_AUTH" \
  python3 loadtest/scripts/d078-capture.py annotate --label "S3 $CONFIG $RUN $MODE" --from "$t0" --to "$t1" >/dev/null \
  || echo "  !! annotate 실패 (run)"
if [ -n "$t_full" ]; then
  GRAFANA_URL="$GRAFANA_URL" GRAFANA_AUTH="$GRAFANA_AUTH" \
    python3 loadtest/scripts/d078-capture.py annotate --label "S3 $CONFIG $RUN drain" --from "$t1" --to "$t_full" >/dev/null \
    || echo "  !! annotate 실패 (drain)"
fi

echo "--- 건수 ---"; cat "$P-counts.txt"
echo "--- 정합성 ---"; cat "$P-verify.txt"
[ -n "$STOCK" ] && { echo "--- 재고 소진 판정 ---"; cat "$P-stockout.txt"; }
echo "--- 차분 ---"; cat "$P-prom-delta.tsv"
echo "--- 디스크 ---"; cat "$P-disk.tsv"
echo "=== S3 $CONFIG $RUN 끝 $(date -u +%FT%TZ) ==="
[ "$reset_rc" = 0 ] || exit 4
[ -n "$aborted" ] && exit 3
exit 0
