#!/usr/bin/env bash
# D-128 P6 순서(docs/plans/D-129.md §5.1): 워밍업 w1 · w2(contend, w2 는 PREV_RUN=w1) → s1(spread, 통과 판정) → c1(contend)
# → x1(D-131 재고 소진, STOCK=1000, J4 · sampler 없음). 러너가 0 이 아닌 코드로 끝나면 멈춘다. s1 무효 시 s2 는 손으로 돈다.
#   KUBECONFIG · CLOUDSDK_ACTIVE_CONFIG_NAME · LB 를 넘겨서 부른다.
set -uo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart
R=loadtest/reports/2026-12-19b
LB="${LB:?}"
run() {
  local name="$1" prev="$2" mode="$3"; shift 3
  echo "RUN_START ${name} ${mode} $(date -u +%FT%TZ)"
  env SESSION_DIR=$R CONFIG=c0 RUN="$name" PREV_RUN="$prev" MODE="$mode" GW_IP="$LB" "$@" \
    bash loadtest/scripts/d078-s3-run.sh > "$R/s3-${name}.log" 2>&1
  local rc=$?
  echo "RUN_END ${name} exit=${rc} $(date -u +%FT%TZ) | $(grep -E 'k6 exit=|워밍업 판정' "$R/s3-${name}.log" | tr '\n' ' ' | cut -c1-220)"
  [ "$rc" = 0 ] || { echo "SEQ_STOP ${name} exit=${rc}"; exit "$rc"; }
}
J="J4=1 J4_DELAY=125 MYSQL_SAMPLE=1"
run w1 "" contend $J
run w2 w1 contend $J
run s1 "" spread $J
grep -q "k6 exit=99" "$R/s3-s1.log" && { echo "INVALID s1 -> s2"; run s2 "" spread $J; }
run c1 "" contend $J
run x1 "" contend STOCK=1000
echo "SEQ_DONE $(date -u +%FT%TZ)"
