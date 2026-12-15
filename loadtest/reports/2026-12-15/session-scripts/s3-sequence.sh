#!/usr/bin/env bash
# D-128 P4 S3 순서(docs/plans/D-128.md §4.3): 워밍업(contend, 2회 이상, 수렴하면 멈춤, 최대 4회) → 측정 c1 · s1 · c2 · s2 · c3 · s3.
# 러너가 0 이 아닌 코드로 끝나면 멈춘다(3 배수 초과, 4 초기화, 5 디스크, 6 lag 도구 Pod, 7 배치). 무효 run 재시도와 D-131 x1 은 손으로 돈다.
#   KUBECONFIG · CLOUDSDK_ACTIVE_CONFIG_NAME 을 넘겨서 부른다.
set -uo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart
R=loadtest/reports/2026-12-15
LB="${LB:?}"
run() {
  local name="$1" prev="$2" mode="$3"
  echo "RUN_START ${name} ${mode} $(date -u +%FT%TZ)"
  SESSION_DIR=$R CONFIG=c0 RUN="$name" PREV_RUN="$prev" MODE="$mode" GW_IP="$LB" J4=1 J4_DELAY=125 MYSQL_SAMPLE=1 \
    bash loadtest/scripts/d078-s3-run.sh > "$R/s3-${name}.log" 2>&1
  local rc=$?
  echo "RUN_END ${name} exit=${rc} $(date -u +%FT%TZ) | $(grep -E 'k6 exit=|워밍업 판정' "$R/s3-${name}.log" | tr '\n' ' ' | cut -c1-220)"
  [ "$rc" = 0 ] || { echo "SEQ_STOP ${name} exit=${rc}"; exit "$rc"; }
}
run w1 "" contend
for i in 2 3 4; do
  run "w$i" "w$((i - 1))" contend
  grep -q "워밍업 판정: 수렴" "$R/s3-w$i.log" && { echo "WARMUP_CONVERGED w$i"; break; }
  [ "$i" = 4 ] && echo "WARMUP_NOT_CONVERGED w4"
done
for spec in c1:contend s1:spread c2:contend s2:spread c3:contend s3:spread; do
  run "${spec%%:*}" "" "${spec##*:}"
done
echo "SEQ_DONE $(date -u +%FT%TZ)"
