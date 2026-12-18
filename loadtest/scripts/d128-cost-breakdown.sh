#!/usr/bin/env bash
# loadtest/scripts/d128-cost-breakdown.sh
#
# D-128 P7 주문당 CPU 분해(docs/plans/D-128.md §6.2). e2e 스택을 로컬에 띄워 k6 와 같은 경로로 주문을 넣고,
# idle 구간과 부하 구간의 컨테이너 cgroup CPU 와 MySQL 문장 요약(계정별 · digest 별)을 남긴다. 집계는 d128-cost-report.py 다.
#
#   OUT=loadtest/reports/<날짜>/d128-cost bash loadtest/scripts/d128-cost-breakdown.sh
#
# 필수: OUT
# 선택: N(측정 주문 수, 기본 3000), CONC(동시 요청, 기본 16), PRODUCTS(상품 수, 기본 200), WARMUP(워밍업 주문, 기본 500),
#       IDLE_S(idle 구간 초, 기본 60), SETTLE_S(워밍업 뒤 idle 전 대기 초, 기본 60), TAG(서비스 이미지 태그, 기본 d128cost), KEEP=1(끝나도 스택 유지)
# 이미지는 미리 만든다: docker build --build-arg SERVICE=<svc> -t <svc>:$TAG . (order · product · payment · notification)
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
: "${OUT:?OUT=<출력 디렉터리> 가 필요하다}"
N="${N:-3000}"; CONC="${CONC:-16}"; PRODUCTS="${PRODUCTS:-200}"; WARMUP="${WARMUP:-500}"; IDLE_S="${IDLE_S:-60}"; SETTLE_S="${SETTLE_S:-60}"
export PEEKCART_IMAGE_TAG="${TAG:-d128cost}"
export E2E_RUN_ID="d128cost-$(date +%s)"
PROJECT=d128cost
SERVICES="mysql order-service product-service payment-service kafka"
mkdir -p "$OUT"
OUT=$(cd "$OUT" && pwd)
RUNNER_OUT=".cache/e2e/$E2E_RUN_ID"

dc() { docker compose -f docker-compose.e2e.yml -p "$PROJECT" "$@"; }
runner() { dc run --rm -T -e E2E_OUT_DIR="/work/out/$E2E_RUN_ID" runner -c "python3 /work/e2e/d128_cost.py $*"; }
teardown() {
  if [ "${KEEP:-0}" = 1 ]; then echo "스택 유지: docker compose -f docker-compose.e2e.yml -p $PROJECT down -v"; return; fi
  dc down -v --remove-orphans >/dev/null 2>&1 || true
}
trap teardown EXIT

# 서비스마다 cgroup CPU 사용량(µs)을 한 줄씩 낸다. 컨테이너를 못 읽으면 멈춘다(0 으로 두지 않는다).
cpu() {
  local stage="$1" svc id usage
  for svc in $SERVICES; do
    id=$(dc ps -q "$svc")
    [ -n "$id" ] || { echo "컨테이너 없음: $svc" >&2; return 1; }
    usage=$(docker exec "$id" cat /sys/fs/cgroup/cpu.stat | awk '$1 == "usage_usec" { print $2 }')
    [ -n "$usage" ] || { echo "cpu.stat 을 못 읽었다: $svc" >&2; return 1; }
    printf '%s\t%s\t%s\t%s\n' "$stage" "$(date +%s.%N)" "$svc" "$usage"
  done
}

echo "== 스택 기동 $(date -u +%T)"
dc build runner >/dev/null
dc up -d --wait --wait-timeout 300 mysql redis kafka pg-stub
dc up -d --wait --wait-timeout 300 order-service product-service payment-service notification-service
mkdir -p "$RUNNER_OUT"

echo "== 시드 상품 $PRODUCTS 개 $(date -u +%T)"
runner seed "$PRODUCTS" 1000000 > "$OUT/seed.txt"

echo "== 워밍업 주문 $WARMUP 건 $(date -u +%T)"
runner load "$WARMUP" "$CONC" > "$OUT/warmup.txt"

# 워밍업 직후에는 뒤처리(커밋 · 정리 · JIT)가 남아 idle 률을 부풀린다(2026-12-18 r2: kafka net 음수).
echo "== 안정 대기 ${SETTLE_S}초 $(date -u +%T)"
sleep "$SETTLE_S"
printf 'stage\tepoch\tservice\tusage_usec\n' > "$OUT/cpu.tsv"
echo "== idle ${IDLE_S}초 $(date -u +%T)"
runner reset > /dev/null
cpu idle_start >> "$OUT/cpu.tsv"
sleep "$IDLE_S"
cpu idle_end >> "$OUT/cpu.tsv"
runner dump "/work/out/$E2E_RUN_ID/idle" > /dev/null
cp -R "$RUNNER_OUT/idle" "$OUT/idle"

echo "== 측정 주문 $N 건 $(date -u +%T)"
runner reset > /dev/null
cpu load_start >> "$OUT/cpu.tsv"
runner load "$N" "$CONC" > "$OUT/load.txt"
cpu load_end >> "$OUT/cpu.tsv"
runner dump "/work/out/$E2E_RUN_ID/load" > /dev/null
cp -R "$RUNNER_OUT/load" "$OUT/load"

{
  echo "run_id	$E2E_RUN_ID"
  echo "commit	$(git rev-parse HEAD)"
  echo "image_tag	$PEEKCART_IMAGE_TAG"
  for svc in order-service product-service payment-service; do
    echo "image_$svc	$(docker image inspect "$svc:$PEEKCART_IMAGE_TAG" --format '{{.Id}}')"
  done
  echo "orders	$N"; echo "concurrency	$CONC"; echo "products	$PRODUCTS"; echo "idle_s	$IDLE_S"; echo "settle_s	$SETTLE_S"
  echo "mysql_variables"
  dc exec -T mysql mysql -uroot -proot -N -B -e "SELECT @@version, @@sync_binlog, @@innodb_flush_log_at_trx_commit, @@log_bin, @@performance_schema" 2>/dev/null
  echo "host_cpus	$(docker info --format '{{.NCPU}}')"
} > "$OUT/meta.tsv"
echo "== 끝 $(date -u +%T) → $OUT"
