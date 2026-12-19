#!/usr/bin/env bash
# 상한 보호: 클러스터 생성(10:53:15Z) + 4시간 전 14:50Z 에 정리가 안 됐으면 클러스터 · loadgen 삭제와 결제 해제를 한다.
# 정상 정리 뒤에는 이 프로세스를 죽인다.
cd /Users/kimgyuill/dev/projects/PeakCart
. .cache/session-env.sh
DEADLINE=$(date -j -u -f "%Y-%m-%dT%H:%M:%SZ" "2026-12-19T14:50:00Z" +%s)
while [ "$(date +%s)" -lt "$DEADLINE" ]; do sleep 30; done
echo "CAP_GUARD fired $(date -u +%FT%TZ)"
CLUSTER_NAME=peekcart-d078 LOADGEN_NAME=peekcart-d078-loadgen bash loadtest/cleanup.sh
gcloud billing projects unlink peekcart-d078 --format='value(billingEnabled)'
echo "CAP_GUARD done $(date -u +%FT%TZ)"
