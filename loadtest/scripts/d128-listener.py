#!/usr/bin/env python3
"""리스너별 레코드 수와 레코드당 평균 처리 시간 (docs/plans/D-128.md P2).

입력은 run 앞뒤의 Pod 지표 원값이다. 한 줄은 `서비스\\tPod\\tPod UID\\t<prometheus 줄>` 이다(d078-s3-run.sh 의 prom_snapshot 형식).
spring-kafka 리스너 타이머 `spring_kafka_listener_seconds_{count,sum}` 만 읽는다. 리스너 id 가 group 이름이라 `name` 은
`<group>-<동시성 자식 번호>` 다(D-128 P1).

    python3 -B loadtest/scripts/d128-listener.py <before.tsv> <after.tsv>

출력(TSV): 서비스 · Pod · 리스너 · 결과 · 레코드 수 차분 · 처리 시간 합 차분(초) · 레코드당 평균(ms).
Pod 가 run 사이에 바뀌었거나(UID 다름) 한쪽에만 있으면 0 이 아니라 '?' 로 남긴다. 재시작된 Pod 의 카운터는 처음부터 다시
세므로 차분이 거짓이 된다. 마지막에 서비스 · 리스너 · 결과별 합계 줄(Pod 칸이 '*')을 붙인다.
"""
import collections
import re
import sys

METRIC = re.compile(r'^spring_kafka_listener_seconds_(count|sum)\{(.*)\}\s+(\S+)$')
LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')


def load(path):
    """(서비스, Pod) -> UID, (서비스, Pod, 리스너, 결과, count|sum) -> 값."""
    uids, values = {}, {}
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            parts = line.rstrip("\n").split("\t", 3)
            if len(parts) != 4:
                continue
            service, pod, uid, sample = parts
            uids[(service, pod)] = uid
            match = METRIC.match(sample)
            if not match:
                continue
            kind, labels, value = match.groups()
            tags = dict(LABEL.findall(labels))
            values[(service, pod, tags.get("name", "?"), tags.get("result", "?"), kind)] = float(value)
    return uids, values


def report(before_path, after_path):
    uids_before, before = load(before_path)
    uids_after, after = load(after_path)
    rows, totals = [], collections.defaultdict(lambda: [0.0, 0.0, True])
    keys = sorted({key[:4] for key in list(before) + list(after)})
    for service, pod, name, result in keys:
        same_pod = (service, pod) in uids_before and uids_before.get((service, pod)) == uids_after.get((service, pod))
        count_b, count_a = before.get((service, pod, name, result, "count")), after.get((service, pod, name, result, "count"))
        sum_b, sum_a = before.get((service, pod, name, result, "sum")), after.get((service, pod, name, result, "sum"))
        total = totals[(service, name, result)]
        if not same_pod or count_a is None or sum_a is None:
            rows.append((service, pod, name, result, "?", "?", "?"))
            total[2] = False
            continue
        # 앞 원값에 없던 타이머는 run 중 첫 레코드에서 생겼다 — 앞 값은 0 이다.
        count = count_a - (count_b or 0.0)
        seconds = sum_a - (sum_b or 0.0)
        total[0] += count
        total[1] += seconds
        rows.append((service, pod, name, result, fmt(count), fmt(seconds), mean_ms(count, seconds)))
    for (service, name, result), (count, seconds, known) in sorted(totals.items()):
        if known:
            rows.append((service, "*", name, result, fmt(count), fmt(seconds), mean_ms(count, seconds)))
        else:
            rows.append((service, "*", name, result, "?", "?", "?"))
    return rows


def fmt(value):
    return f"{value:g}"


def mean_ms(count, seconds):
    return f"{seconds / count * 1000:.2f}" if count > 0 else "-"


def main(argv):
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    print("service\tpod\tlistener\tresult\trecords\tseconds\tmean_ms")
    for row in report(argv[1], argv[2]):
        print("\t".join(row))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
