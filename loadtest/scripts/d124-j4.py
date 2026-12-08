#!/usr/bin/env python3
"""D-124 J4 · D-119 효과 계산 (docs/plans/D-124.md §3.2).

d078-s3-run.sh J4=1 이 남긴 `<run>-j4.tsv` 를 읽어 run 마다 다음을 낸다.

- J4: 부하 구간 [load_start, load_end] 와 단독 구간 [alone_start, full] 의 획득 1회당 점유 · 서버 시간.
  점유비(부하 ÷ 단독)가 1.2 이하면 "점유 증가 없음", 넘으면 D-110 식
  (부하 서버 시간 − 단독 서버 시간) ÷ (부하 점유 − 단독 점유) 이 0.7 이상이면 DB 쪽, 0.3 이하면 앱 쪽, 사이는 혼합.
- 발행비: 부하 구간의 발행 성공 증가 ÷ orders 증가. 0.9 이상이면 "발행이 수신을 따라간다".

무효는 0 이 아니라 미판정이다: 시점 누락 · 중복, Pod 변경, '?' 값, 단독 구간 획득 200 미만, counter 역전.
판정은 유효한 contend run 의 중앙값으로 한다.

사용: python3 loadtest/scripts/d124-j4.py loadtest/reports/<날짜>/s3/c0 [run ...]
      run 을 주면 그 run 만 읽는다(D-108 부하 판정에서 무효인 run 을 빼는 데 쓴다).
"""
import csv
import statistics
import sys
from pathlib import Path

STAGES = ("load_start", "load_end", "alone_start", "full")
MIN_ALONE_ACQUISITIONS = 200
OCCUPANCY_LIMIT = 1.2
DB_SIDE, APP_SIDE = 0.7, 0.3
PUBLISH_KEEPS_UP = 0.9


class Invalid(Exception):
    """이 run 의 이 값은 미판정이다."""


def number(row, key):
    raw = row[key]
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise Invalid(f"{row['stage']} {key}={raw!r}") from None
    if value != value or value in (float("inf"), float("-inf")) or value < 0:
        raise Invalid(f"{row['stage']} {key}={raw!r}")
    return value


def load_stages(path):
    stages, mode = {}, None
    with open(path, encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            stages.setdefault(row["stage"], []).append(row)
            mode = mode or row.get("mode")
    return stages, mode


def stage_rows(stages, names):
    found = {}
    for name in names:
        rows = stages.get(name)
        if not rows:
            raise Invalid(f"시점 누락: {name}")
        if len({row['epoch'] for row in rows}) != 1:
            raise Invalid(f"시점 중복: {name}")
        found[name] = rows
    pods = {name: sorted((row["pod"], row["uid"]) for row in rows) for name, rows in found.items()}
    if any(pod == "?" or uid == "?" for listing in pods.values() for pod, uid in listing):
        raise Invalid("Pod 를 읽지 못함")
    if len({tuple(listing) for listing in pods.values()}) != 1:
        raise Invalid("Pod 변경")
    return found


def pod_sum(rows, key):
    return sum(number(row, key) for row in rows)


def shared(rows, key):
    # orders · performance_schema 값은 시점 값이라 Pod 줄마다 같다.
    values = {row[key] for row in rows}
    if len(values) != 1:
        raise Invalid(f"{rows[0]['stage']} {key} 불일치")
    return number(rows[0], key)


def delta(start, end, what):
    value = end - start
    if value < 0:
        raise Invalid(f"counter 역전: {what}")
    return value


def j4(stages):
    rows = stage_rows(stages, STAGES)
    window = {}
    for label, (start, end) in {"load": ("load_start", "load_end"), "alone": ("alone_start", "full")}.items():
        acquisitions = delta(pod_sum(rows[start], "hikari_usage_count"), pod_sum(rows[end], "hikari_usage_count"),
                             f"{label} 획득 수")
        hold = delta(pod_sum(rows[start], "hikari_usage_sum_s"), pod_sum(rows[end], "hikari_usage_sum_s"),
                     f"{label} 점유")
        try:
            server_ps = delta(shared(rows[start], "ps_timer_ps"), shared(rows[end], "ps_timer_ps"),
                              f"{label} 서버 시간")
        except Invalid as error:
            raise Invalid(f"performance_schema 에서 peekcart_order 행을 읽지 못함 ({error})") from None
        window[label] = {"acq": acquisitions, "hold_s": hold, "server_s": server_ps / 1e12}
    if window["alone"]["acq"] < MIN_ALONE_ACQUISITIONS:
        raise Invalid(f"단독 구간 획득 {window['alone']['acq']:.0f} < {MIN_ALONE_ACQUISITIONS}")
    if window["load"]["acq"] <= 0:
        raise Invalid("부하 구간 획득 0")
    per = {label: {"hold": w["hold_s"] / w["acq"], "server": w["server_s"] / w["acq"]} for label, w in window.items()}
    if per["alone"]["hold"] <= 0:
        raise Invalid("단독 점유 0")
    occupancy = per["load"]["hold"] / per["alone"]["hold"]
    growth = per["load"]["hold"] - per["alone"]["hold"]
    ratio = (per["load"]["server"] - per["alone"]["server"]) / growth if growth else None
    return {
        "load_acq": window["load"]["acq"], "alone_acq": window["alone"]["acq"],
        "hold_load_ms": per["load"]["hold"] * 1000, "hold_alone_ms": per["alone"]["hold"] * 1000,
        "server_load_ms": per["load"]["server"] * 1000, "server_alone_ms": per["alone"]["server"] * 1000,
        "occupancy": occupancy, "ratio": ratio,
    }


def publish_ratio(stages):
    rows = stage_rows(stages, ("load_start", "load_end"))
    published = delta(pod_sum(rows["load_start"], "publish_success"), pod_sum(rows["load_end"], "publish_success"),
                      "발행 성공")
    orders = delta(shared(rows["load_start"], "orders"), shared(rows["load_end"], "orders"), "orders")
    if orders <= 0:
        raise Invalid("부하 구간 주문 0")
    return published / orders


def j4_verdict(occupancy, ratio):
    if occupancy <= OCCUPANCY_LIMIT:
        return "점유 증가 없음"
    if ratio is None:
        return "미판정(점유 차이 0)"
    if ratio >= DB_SIDE:
        return "DB 쪽"
    if ratio <= APP_SIDE:
        return "앱 쪽"
    return "혼합"


def publish_verdict(ratio):
    return "발행이 수신을 따라간다" if ratio >= PUBLISH_KEEPS_UP else "따라가지 못한다"


def fmt(value, digits=3):
    return "-" if value is None else f"{value:.{digits}f}"


def main(argv):
    if len(argv) < 2:
        print("사용: python3 loadtest/scripts/d124-j4.py <s3/CONFIG 디렉터리> [run ...]", file=sys.stderr)
        return 2
    root = Path(argv[1])
    wanted = argv[2:]
    paths = [root / f"{run}-j4.tsv" for run in wanted] if wanted else sorted(root.glob("*-j4.tsv"))
    if not paths:
        print(f"!! j4.tsv 없음: {root}", file=sys.stderr)
        return 1
    print("run\tmode\tj4\tload_acq\talone_acq\thold_load_ms\thold_alone_ms\tserver_load_ms\tserver_alone_ms"
          "\toccupancy\tratio\tj4_verdict\tpublish\tpublish_verdict")
    j4_valid, publish_valid = [], []
    for path in paths:
        run = path.name.removesuffix("-j4.tsv")
        if not path.exists():
            print(f"{run}\t-\t미판정(파일 없음)" + "\t-" * 11)
            continue
        stages, mode = load_stages(path)
        contend = mode == "contend"
        try:
            result = j4(stages)
            status = "유효"
            verdict = j4_verdict(result["occupancy"], result["ratio"])
            if contend:
                j4_valid.append(result)
        except Invalid as error:
            result, status, verdict = None, f"미판정({error})", "-"
        try:
            publish = publish_ratio(stages)
            publish_text = publish_verdict(publish)
            if contend:
                publish_valid.append(publish)
        except Invalid as error:
            publish, publish_text = None, f"미판정({error})"
        cells = ["-"] * 8 if result is None else [
            f"{result['load_acq']:.0f}", f"{result['alone_acq']:.0f}",
            fmt(result["hold_load_ms"]), fmt(result["hold_alone_ms"]),
            fmt(result["server_load_ms"]), fmt(result["server_alone_ms"]),
            fmt(result["occupancy"]), fmt(result["ratio"])]
        print("\t".join([run, mode or "?", status, *cells, verdict, fmt(publish), publish_text]))

    print()
    if j4_valid:
        occupancy = statistics.median(r["occupancy"] for r in j4_valid)
        ratios = [r["ratio"] for r in j4_valid if r["ratio"] is not None]
        ratio = statistics.median(ratios) if ratios else None
        print(f"J4 (유효 contend run {len(j4_valid)}개 중앙값): 점유비 {fmt(occupancy)}, 비율 {fmt(ratio)}"
              f" -> {j4_verdict(occupancy, ratio)}")
    else:
        print("J4: 미판정 (유효 contend run 없음)")
    if publish_valid:
        publish = statistics.median(publish_valid)
        print(f"발행비 (유효 contend run {len(publish_valid)}개 중앙값): {fmt(publish)} -> {publish_verdict(publish)}")
    else:
        print("발행비: 미판정 (유효 contend run 없음)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
