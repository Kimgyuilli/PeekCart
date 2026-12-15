#!/usr/bin/env bash
# D-078·D-108 재측정 S3-7: 측정 run 마다 원 시계열 export (loadtest/captures.md 의 S3 항목 구간).
# 2026-10-25 세션 스크립트(loadtest/reports/2026-10-25/session-scripts/s3-export.sh)를 옮기고 산출 경로를 인자로 받게 했다.
#   d078-5        경합 런:            t0 - 60 ~ t1 + 120
#   d078-5-drain  런 시작~backlog 0: t0 ~ t_full + 60
#   d078-6        배수 구간:          t1 ~ t_full
#   d078-jvm      경합 런 1개(JVM_RUN, 기본 c2): t0 - 60 ~ t1 + 120
#   d128          런 시작~backlog 0 (D128=1 일 때, docs/plans/D-128.md §4): t0 - 60 ~ t_full + 60
# 사용: SESSION_DIR=loadtest/reports/<날짜> CONFIG=c0 RUNS="c1 c2 c3 s1" [D128=1] bash loadtest/scripts/d078-s3-export.sh
set -uo pipefail
ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
: "${SESSION_DIR:?}" "${CONFIG:?}"
case "$SESSION_DIR" in /*) BASE="$SESSION_DIR" ;; *) BASE="$ROOT/$SESSION_DIR" ;; esac
S3="$BASE/s3/$CONFIG"
OUT="$BASE/grafana"
JVM_RUN="${JVM_RUN:-c2}"
export PROM_URL=http://localhost:9090
mkdir -p "$OUT"
# 종료 코드는 export 실패 · 시각 누락 수다. 마지막 줄의 조건식 결과가 종료 코드가 되면 실패 없이도 1 이 나온다(D-124 S5 기록).
fail=0
for run in ${RUNS:?}; do
  tf_file="$S3/${run}-times.tsv"
  [ -f "$tf_file" ] || tf_file="$S3/warmup/${run}-times.tsv"
  t() { awk -v k="$1" '$1 == k { print $2 }' "$tf_file"; }
  t0=$(t t0); t1=$(t t1); tf=$(t t_full)
  if [ -z "$t0" ] || [ -z "$t1" ] || [ -z "$tf" ] || [ "$tf" = "-" ]; then
    echo "!! $run: 시각이 없다(times.tsv)"; fail=$((fail + 1)); continue
  fi
  ex() { python3 loadtest/scripts/d078-capture.py export --item "$1" --label "s3-${CONFIG}-${run}" --from "$2" --to "$3" --out-dir "$OUT" | sed 's/^/  /' || { echo "  !! export 실패: $1 $run"; fail=$((fail + 1)); }; }
  ex d078-5 $((t0 - 60)) $((t1 + 120))
  ex d078-5-drain "$t0" $((tf + 60))
  ex d078-6 "$t1" "$tf"
  [ "$run" = "$JVM_RUN" ] && ex d078-jvm $((t0 - 60)) $((t1 + 120))
  [ "${D128:-0}" = 1 ] && ex d128 $((t0 - 60)) $((tf + 60))
done
exit "$fail"
