#!/usr/bin/env bash
# D-131 §3.1 재고 소진 run. D-128 P4 측정 run 이 모두 끝난 뒤 한 번 돈다(무효면 RUN=x2).
#   KUBECONFIG · CLOUDSDK_ACTIVE_CONFIG_NAME · LB 를 넘겨서 부른다. 사용: x1.sh <run 이름>
set -uo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart
R=loadtest/reports/2026-12-15
LB="${LB:?}"
name="${1:-x1}"
echo "RUN_START ${name} contend STOCK=1000 $(date -u +%FT%TZ)"
SESSION_DIR=$R CONFIG=c0 RUN="$name" MODE=contend GW_IP="$LB" STOCK=1000 \
  bash loadtest/scripts/d078-s3-run.sh > "$R/s3-${name}.log" 2>&1
rc=$?
echo "RUN_END ${name} exit=${rc} $(date -u +%FT%TZ) | $(grep -E 'k6 exit=|^exit ' "$R/s3-${name}.log" | tr '\n' ' ' | cut -c1-220)"
