#!/usr/bin/env bash
# D-129 §5 4~6: S0 → w-before → R1 → R2 × 3 → payment after 로 전환 → w-after → R3 × 3 → R4 × 3.
# r 은 §4.2 예시 값 20(러너 기본값), S0 결과로 사후 확인한다. 10:20Z 뒤에는 새 run 을 시작하지 않는다(상한 4시간, export 몫).
# CONTINUE=1 이면 시각 제한 없이, 이미 끝난 run(RUN_END 기록)은 건너뛴다(2026-12-19 09:2x 사용자: 상한을 넘어도 마무리).
set -uo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart
R=loadtest/reports/2026-12-19b
LB="${LB:?}"
AR=asia-northeast3-docker.pkg.dev/peekcart-d078/peekcart/payment-service
BEFORE=sha256:2a2b80190a887014a324237db873e508018d56d6d3dbf9270cb4b3d822b801ea
AFTER=sha256:e09953a929b97e0cc948a14cc6c6dfc7f9461aab509ae080e9d8cc943db0f7b3
STOP_AT=$(date -j -u -f "%Y-%m-%dT%H:%M:%SZ" "2026-12-19T10:20:00Z" +%s)
run() {
  local name="$1" image="$2" digest="$3"; shift 3
  if [ "${CONTINUE:-}" = 1 ]; then
    grep -q "RUN_END ${name} " $R/resume-chain.log $R/d129-continue.log 2>/dev/null && { echo "SKIP ${name}"; return 0; }
  else
    [ "$(date +%s)" -lt "$STOP_AT" ] || { echo "CAP_STOP before ${name} $(date -u +%FT%TZ)"; exit 20; }
  fi
  echo "RUN_START ${name} $(date -u +%FT%TZ)"
  env SESSION_DIR=$R RUN="$name" IMAGE="$image" EXPECT_IMAGE="$digest" GW_IP="$LB" "$@" \
    bash loadtest/scripts/d129-run.sh > "$R/d129-${name}.log" 2>&1
  local rc=$?
  echo "RUN_END ${name} exit=${rc} $(date -u +%FT%TZ) | $(grep -m1 '부하 판정' "$R/d129-${name}.log" | cut -c1-160)"
  case "$rc" in 0|3|7|8) ;; *) echo "SEQ_STOP ${name} exit=${rc}"; exit "$rc" ;; esac
}
run s0 before $BEFORE MIX=all_ok RPS=40 DUR=60s
run w-before before $BEFORE MIX=delay
run r1 before $BEFORE MIX=basic POD_KILL_AT=30
for i in 1 2 3; do run r2-$i before $BEFORE MIX=delay; done
echo "SWITCH after start $(date -u +%FT%TZ)"
[ "${CONTINUE:-}" = 1 ] && kubectl -n peekcart get deploy/payment-service -o jsonpath='{.spec.template.spec.containers[0].image}' | grep -q "$AFTER" && echo "SWITCH already after" || \
kubectl -n peekcart set image deploy/payment-service "payment-service=${AR}@${AFTER}" >/dev/null \
  && kubectl -n peekcart rollout status deploy/payment-service --timeout=600s >/dev/null || { echo "SEQ_STOP switch"; exit 10; }
echo "SWITCH after done $(date -u +%FT%TZ)"
run w-after after $AFTER MIX=delay
for i in 1 2 3; do run r3-$i after $AFTER MIX=delay; done
for i in 1 2 3; do run r4-$i after $AFTER MIX=delay POD_KILL_AT=30; done
echo "SEQ_DONE $(date -u +%FT%TZ)"
