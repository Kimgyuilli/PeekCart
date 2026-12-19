#!/usr/bin/env bash
# D-129 R1 · R4 재측정(#309 로 Pod 삭제를 k6 setup 끝부터 센 뒤). w-before → R1 → payment after 전환 → w-after → R4 × 3.
set -uo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart
R=loadtest/reports/2026-12-19c
LB="${LB:?}"
AR=asia-northeast3-docker.pkg.dev/peekcart-d078/peekcart/payment-service
BEFORE=sha256:2a2b80190a887014a324237db873e508018d56d6d3dbf9270cb4b3d822b801ea
AFTER=sha256:e09953a929b97e0cc948a14cc6c6dfc7f9461aab509ae080e9d8cc943db0f7b3
run() {
  local name="$1" image="$2" digest="$3"; shift 3
  echo "RUN_START ${name} $(date -u +%FT%TZ)"
  env SESSION_DIR=$R RUN="$name" IMAGE="$image" EXPECT_IMAGE="$digest" GW_IP="$LB" "$@" \
    bash loadtest/scripts/d129-run.sh > "$R/d129-${name}.log" 2>&1
  local rc=$?
  echo "RUN_END ${name} exit=${rc} $(date -u +%FT%TZ) | $(grep -m1 '부하 판정' "$R/d129-${name}.log" | cut -c1-160)"
  case "$rc" in 0|3|7|8) ;; *) echo "SEQ_STOP ${name} exit=${rc}"; exit "$rc" ;; esac
}
if [ "${RESUME:-}" != after ]; then
run w-before before $BEFORE MIX=delay
run r1 before $BEFORE MIX=basic POD_KILL_AT=30
echo "SWITCH after start $(date -u +%FT%TZ)"
kubectl -n peekcart set image deploy/payment-service "payment-service=${AR}@${AFTER}" >/dev/null \
  && kubectl -n peekcart rollout status deploy/payment-service --timeout=600s >/dev/null || { echo "SEQ_STOP switch"; exit 10; }
echo "SWITCH after done $(date -u +%FT%TZ)"
fi
# 종료 중인 이전 Pod 가 사라질 때까지 기다린다(11:39 첫 실행에서 가드가 before Pod 를 읽고 멈췄다)
for _ in $(seq 1 60); do [ "$(kubectl -n peekcart get pod -l app=payment-service --no-headers | wc -l | tr -d " ")" = 1 ] && break; sleep 5; done
run w-after after $AFTER MIX=delay
for i in 1 2 3; do run r4-$i after $AFTER MIX=delay POD_KILL_AT=30; done
echo "SEQ_DONE $(date -u +%FT%TZ)"
