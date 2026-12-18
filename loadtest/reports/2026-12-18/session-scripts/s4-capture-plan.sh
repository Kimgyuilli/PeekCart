#!/usr/bin/env bash
# D-128 P6 캡처 계획(2026-12-15 사본에서 run 목록만 바꿨다). s1 · c1 은 d078-5 · d078-5-drain · d078-6 · d128, c1 은 d078-jvm 도.
# x1(D-131 재고 소진)은 d128 만. GRAFANA_URL=http://localhost:3001(grafana-auth-proxy.py) 로 부른다.
set -uo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart
R=loadtest/reports/2026-12-18
S3=$R/s3/c0
PLAN=$R/grafana/capture-plan.tsv
mkdir -p "$R/grafana"
: > "$PLAN"
fail=0
for run in s1 c1 x1; do
  t() { awk -v k="$1" '$1 == k { print $2 }' "$S3/${run}-times.tsv"; }
  t0=$(t t0); t1=$(t t1); tf=$(t t_full)
  if [ -z "$t0" ] || [ -z "$t1" ] || [ -z "$tf" ] || [ "$tf" = "-" ]; then echo "!! $run: 시각 없음"; fail=$((fail + 1)); continue; fi
  p() { python3 loadtest/scripts/d078-capture.py plan --item "$1" --label "s3-c0-${run}" --from "$2" --to "$3" >> "$PLAN" || fail=$((fail + 1)); }
  if [ "$run" != x1 ]; then
    p d078-5 $((t0 - 60)) $((t1 + 120))
    p d078-5-drain "$t0" $((tf + 60))
    p d078-6 "$t1" "$tf"
  fi
  [ "$run" = c1 ] && p d078-jvm $((t0 - 60)) $((t1 + 120))
  p d128 $((t0 - 60)) $((tf + 60))
done
wc -l < "$PLAN"
exit "$fail"
