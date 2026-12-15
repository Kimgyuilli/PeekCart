#!/usr/bin/env bash
# 지연 집계(loadtest/captures.md §세션 뒤 정리): 모든 run 의 saga · outbox TSV 를 d078-latency.py 로 집계해 latency-summary.txt 에 남긴다.
# 측정 run(c1~c3 · s1~s3)과 D-131 x1 의 TSV 는 커밋하고, 워밍업 · 배치 전 무효 run 의 TSV 는 이 집계만 남긴다.
set -uo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart
R=loadtest/reports/2026-12-15
echo "# $R 지연 집계 (D-128 P4 · D-131 x1)"
echo "#"
echo "# 만든 방법: 이 세션의 TSV 를 loadtest/scripts/d078-latency.py 로 집계했다. 백분위는 nearest-rank, 단위는 ms 다."
echo "# 워밍업(s3/c0/warmup)과 배치 고정 전 run(s3/c0-unplaced)은 TSV 를 커밋하지 않고 이 집계만 남긴다."
for d in s3/c0-unplaced/warmup/w1 s3/c0-unplaced/warmup/w2 s3/c0-unplaced/warmup/w3 \
         s3/c0/warmup/w1 s3/c0/warmup/w2 s3/c0/warmup/w3 \
         s3/c0/c1 s3/c0/s1 s3/c0/c2 s3/c0/s2 s3/c0/c3 s3/c0/s3 s3/c0/x1; do
  echo
  echo "## $d"
  echo "\$ python3 loadtest/scripts/d078-latency.py saga $R/$d-saga.tsv"
  python3 loadtest/scripts/d078-latency.py saga "$R/$d-saga.tsv"
  echo "\$ python3 loadtest/scripts/d078-latency.py outbox $R/$d-outbox-order.tsv $R/$d-outbox-product.tsv"
  python3 loadtest/scripts/d078-latency.py outbox "$R/$d-outbox-order.tsv" "$R/$d-outbox-product.tsv"
done
