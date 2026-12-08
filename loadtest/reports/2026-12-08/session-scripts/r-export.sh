#!/usr/bin/env bash
# D-124 R 측정 run 원 시계열 export. runs.tsv 의 측정 run(셀 r1 은 버리는 run 이라 뺀다, outage 는 버리는 run 이 없다)마다
# d078-1·d078-2·d078-4 를 run 구간 ±30초로, JVM 은 R2 detail r3 하나만 뽑는다. 클러스터를 지운 뒤 다시 그리기 위한 것이다.
#   bash loadtest/reports/2026-12-08/session-scripts/r-export.sh
set -uo pipefail
cd "$(git rev-parse --show-toplevel)"
BASE=loadtest/reports/2026-12-08
OUT="$BASE/grafana"
export PROM_URL=http://localhost:9090
mkdir -p "$OUT"
n=0; fail=0
while IFS=$'\t' read -r tag start end; do
  [ -n "$tag" ] || continue
  case "$tag" in *" r1") continue ;; esac
  slug="r-$(printf '%s' "$tag" | tr '[:upper:] ' '[:lower:]-')"
  for item in d078-1 d078-2 d078-4; do
    python3 loadtest/scripts/d078-capture.py export --item "$item" --label "$slug" \
      --from $((start - 30)) --to $((end + 30)) --out-dir "$OUT" >/dev/null || { echo "!! export 실패: $item $tag"; fail=1; }
  done
  [ "$tag" = "L1 detail ON r3" ] && { python3 loadtest/scripts/d078-capture.py export --item d078-jvm --label "$slug" \
      --from $((start - 30)) --to $((end + 30)) --out-dir "$OUT" >/dev/null || { echo "!! export 실패: d078-jvm $tag"; fail=1; }; }
  n=$((n + 1))
done < "$BASE/r-runs/runs.tsv"
echo "run ${n}개 export, 파일 $(ls "$OUT"/*.json 2>/dev/null | wc -l | tr -d ' ')개"
exit $fail
