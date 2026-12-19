#!/usr/bin/env bash
# 08:31 사고 뒤 이어 돌기: product 가 without 인 채로 시작한 D-129 s0 가 끝나길 기다려 s0-dev 로 옮기고,
# ADR-0053 비교의 나머지(snw · sn1 · sn2 · after 전환 · saw · sa2)를 돈 뒤, product 가 after 임을 확인하고 D-129 순서를 돈다.
set -uo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart
R=loadtest/reports/2026-12-19b
while pgrep -f "loadtest/scripts/d129-run.sh" >/dev/null; do sleep 10; done
echo "S0_DEV ended $(date -u +%FT%TZ) $(grep -m1 '부하 판정' $R/d129-s0.log | cut -c1-120)"
mv $R/d129-s0.log $R/d129-s0-dev.log
for f in $R/d129/before/s0*; do [ -e "$f" ] && mv "$f" "$(dirname "$f")/s0-dev${f##*/s0}"; done
ls $R/d129/before | head -40
RESUME=without bash $R/session-scripts/adr0053-sequence.sh; echo "ADR0053_RESUME exit=$?"
AFTER=sha256:388e88f2d30618722bd39d85efefb85b8371704d18d470ea2b7edb466336ebb9
ids=$(kubectl -n peekcart get pod -l app=product-service --field-selector=status.phase=Running \
      -o jsonpath='{range .items[*]}{.metadata.deletionTimestamp}{"|"}{.status.containerStatuses[0].imageID}{"\n"}{end}' | awk -F'|' '$1==""{print $2}')
if [ "$(printf '%s\n' "$ids" | grep -c "$AFTER")" != 3 ]; then
  echo "product 가 after 가 아니다. 전환한다"
  kubectl -n peekcart set image deploy/product-service "product-service=asia-northeast3-docker.pkg.dev/peekcart-d078/peekcart/product-service@${AFTER}" >/dev/null
  kubectl -n peekcart rollout status deploy/product-service --timeout=600s >/dev/null || { echo "CHAIN_STOP product after"; exit 10; }
fi
bash $R/session-scripts/d129-sequence.sh; echo "D129_SEQ exit=$?"
