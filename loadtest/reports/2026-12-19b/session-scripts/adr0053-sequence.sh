#!/usr/bin/env bash
# ADR-0053 비교 순서(docs/plans/D-129.md §5.1.1): sa1(after) → product 를 without 으로 rollout → snw(워밍업) → sn1 → sn2
# → product 를 after 로 rollout → saw(워밍업) → sa2. 모두 spread, P6 과 같은 러너 · J4 설정이다.
# 무효인 측정 run 은 같은 자리에서 한 번 다시 돈다(<이름>b). 러너가 0 · 99(무효) 밖의 코드로 끝나면 멈춘다.
# rollout 뒤에는 세 Pod 가 기대 digest 로 Ready 이고 토픽 가드를 통과해야 다음 run 을 돈다.
#   KUBECONFIG · CLOUDSDK_ACTIVE_CONFIG_NAME · LB 를 넘겨서 부른다.
set -uo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart
R=loadtest/reports/2026-12-19b
LB="${LB:?}"
AR=asia-northeast3-docker.pkg.dev/peekcart-d078/peekcart/product-service
AFTER=sha256:388e88f2d30618722bd39d85efefb85b8371704d18d470ea2b7edb466336ebb9
WITHOUT=sha256:5ad7ac9434add058407dab65860855371eba7ff56ba78251230aa7b766724ee4

once() {
  local name="$1"
  echo "RUN_START ${name} $(date -u +%FT%TZ)"
  env SESSION_DIR=$R CONFIG=c0 RUN="$name" PREV_RUN="" MODE=spread GW_IP="$LB" J4=1 J4_DELAY=125 MYSQL_SAMPLE=1 \
    bash loadtest/scripts/d078-s3-run.sh > "$R/s3-${name}.log" 2>&1
  local rc=$?
  echo "RUN_END ${name} exit=${rc} $(date -u +%FT%TZ) | $(grep -E 'k6 exit=|부하 판정' "$R/s3-${name}.log" | tr '\n' ' ' | cut -c1-220)"
  return "$rc"
}

# 측정 run: 무효(k6 exit 99)면 같은 자리에서 한 번 더 돈다. 다른 비정상 코드는 멈춘다.
measure() {
  local name="$1" rc
  once "$name"; rc=$?
  if [ "$rc" = 0 ] && grep -q 'k6 exit=99' "$R/s3-${name}.log"; then rc=99; fi
  if [ "$rc" = 99 ]; then
    echo "INVALID ${name} -> ${name}b"
    once "${name}b"; rc=$?
  fi
  [ "$rc" = 0 ] || [ "$rc" = 99 ] || { echo "SEQ_STOP ${name} exit=${rc}"; exit "$rc"; }
}

warmup() {
  once "$1"; local rc=$?
  [ "$rc" = 0 ] || [ "$rc" = 99 ] || { echo "SEQ_STOP $1 exit=${rc}"; exit "$rc"; }
}

switch() {
  local label="$1" digest="$2"
  echo "SWITCH ${label} start $(date -u +%FT%TZ)"
  kubectl -n peekcart set image deploy/product-service "product-service=${AR}@${digest}" >/dev/null \
    && kubectl -n peekcart rollout status deploy/product-service --timeout=600s >/dev/null \
    || { echo "SEQ_STOP switch ${label} rollout"; exit 10; }
  local ids
  # 종료 중인 이전 Pod 는 빼고 본다(2026-12-19b 08:30 첫 실행에서 종료 중 Pod 1개를 세어 멈췄다)
  ids=$(kubectl -n peekcart get pod -l app=product-service --field-selector=status.phase=Running \
        -o jsonpath='{range .items[*]}{.metadata.deletionTimestamp}{"|"}{.status.containerStatuses[0].imageID}{"\n"}{end}' \
        | awk -F'|' '$1==""{print $2}')
  [ "$(printf '%s\n' "$ids" | grep -c "$digest")" = 3 ] && [ "$(printf '%s\n' "$ids" | grep -c .)" = 3 ] \
    || { echo "SEQ_STOP switch ${label} imageID: $ids"; exit 11; }
  python3 scripts/kafka-topic-state-guard.py --services order,product,payment --evidence-dir "$R/s3-topic-guard-${label}" \
    > "$R/s3-topic-guard-${label}.txt" 2>&1 || { echo "SEQ_STOP switch ${label} topic guard"; exit 12; }
  echo "SWITCH ${label} done $(date -u +%FT%TZ)"
}

if [ "${RESUME:-}" = without ]; then
  python3 scripts/kafka-topic-state-guard.py --services order,product,payment --evidence-dir "$R/s3-topic-guard-without" > "$R/s3-topic-guard-without.txt" 2>&1 || { echo "SEQ_STOP topic guard without"; exit 12; }
else
  measure sa1
  switch without "$WITHOUT"
fi
warmup snw
measure sn1
measure sn2
switch after "$AFTER"
warmup saw
measure sa2
echo "SEQ_DONE $(date -u +%FT%TZ)"
