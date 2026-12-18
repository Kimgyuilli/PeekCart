#!/usr/bin/env python3
"""D-128 P7 주문당 CPU 분해 집계 (docs/plans/D-128.md §6.2 · §6.3).

d128-cost-breakdown.sh 의 출력 디렉터리를 읽어 주문당 값을 낸다.

    python3 -B loadtest/scripts/d128-cost-report.py <OUT> [--gke <GKE run 접두사, 예: loadtest/reports/2026-12-18/s3/c0/s1>]

- 컨테이너 CPU: 부하 구간 사용량 ÷ 주문 수(gross)와, idle 구간의 초당 사용량을 부하 구간 길이만큼 뺀 값(net).
- MySQL: 계정별 문장 CPU(SUM_CPU_TIME)의 주문당 값과, MySQL 컨테이너 CPU 중 문장 CPU 합 밖의 몫(커밋 · 백그라운드 · 연결).
- digest: 문장 CPU 상위와 그 몫(MySQL 컨테이너 net CPU 대비).
- --gke 를 주면 계정별 주문당 문장 수를 GKE run 의 ps.tsv(run 전체, 주문 10,201건)와 견준다. 10% 를 넘으면 '차이' 다.
읽지 못한 값은 0 이 아니라 '?' 다.
"""
import argparse
import collections
import csv
import sys
from pathlib import Path

PS = 1e12             # performance_schema 타이머 단위(피코초) -> 초
GKE_ORDERS = 10201
GAP = 0.10
TOP = 15


def tsv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def kv(path):
    out = {}
    for line in Path(path).read_text().splitlines():
        if "\t" in line:
            k, v = line.split("\t", 1)
            out[k] = v
    return out


def cpu_windows(out):
    """서비스 -> {idle: (초, µs), load: (초, µs)}."""
    rows = tsv(out / "cpu.tsv")
    marks = collections.defaultdict(dict)
    for r in rows:
        marks[r["service"]][r["stage"]] = (float(r["epoch"]), int(r["usage_usec"]))
    result = {}
    for svc, m in marks.items():
        w = {}
        for name in ("idle", "load"):
            a, b = m.get(name + "_start"), m.get(name + "_end")
            if a and b:
                w[name] = (b[0] - a[0], b[1] - a[1])
        result[svc] = w
    return result


def by_user(path):
    """계정 -> 문장 수, 서버 초, CPU 초."""
    agg = collections.defaultdict(lambda: [0, 0.0, 0.0])
    for r in tsv(path):
        a = agg[r["USER"]]
        a[0] += int(r["COUNT_STAR"])
        a[1] += int(r["SUM_TIMER_WAIT"]) / PS
        a[2] += int(r["SUM_CPU_TIME"]) / PS
    return agg


def gke_statements(prefix):
    """GKE run ps.tsv 의 계정별 문장 수(before -> after 차분, host 별로 맞춘다)."""
    rows = tsv(Path(str(prefix) + "-ps.tsv"))
    v = {}
    for r in rows:
        if r["kind"] == "stmt":
            v.setdefault((r["user"], r["host"], r["event"]), {})[r["stage"]] = int(r["count"])
    agg = collections.defaultdict(int)
    for (user, _, _), s in v.items():
        if "after" in s:
            agg[user] += s["after"] - s.get("before", 0)
    return agg


def fmt(x, d=2):
    return "?" if x is None else f"{x:.{d}f}"


def report(out, gke, stream):
    out = Path(out)
    load = kv(out / "load.txt")
    n = int(load["orders"])
    windows = cpu_windows(out)
    load_s = windows["mysql"]["load"][0]
    idle_s = windows["mysql"]["idle"][0]
    print(f"주문 {n}건, 부하 구간 {load_s:.1f}초(초당 {n / load_s:.1f}건), idle 구간 {idle_s:.1f}초", file=stream)

    print("CPU\tservice\tgross ms/주문\tnet ms/주문\tidle 코어\t부하 평균 코어", file=stream)
    net_cpu = {}
    for svc, w in sorted(windows.items()):
        if "load" not in w or "idle" not in w:
            print(f"CPU\t{svc}\t?\t?\t?\t?", file=stream)
            continue
        (ls, lu), (is_, iu) = w["load"], w["idle"]
        idle_rate = iu / is_
        gross = lu / n / 1000
        net = (lu - idle_rate * ls) / n / 1000
        net_cpu[svc] = net
        print(f"CPU\t{svc}\t{gross:.2f}\t{net:.2f}\t{idle_rate / 1e6:.3f}\t{lu / ls / 1e6:.3f}", file=stream)

    load_users, idle_users = by_user(out / "load" / "by-user.tsv"), by_user(out / "idle" / "by-user.tsv")
    print("계정\tuser\t문장/주문(gross)\t문장/주문(net)\t서버 ms/주문\t문장 CPU ms/주문(net)", file=stream)
    stmt_cpu = 0.0
    for user in sorted(load_users):
        c, t, cpu = load_users[user]
        ic, _, icpu = idle_users.get(user, (0, 0.0, 0.0))
        net_c = c - ic / idle_s * load_s
        net_cpu_s = cpu - icpu / idle_s * load_s
        stmt_cpu += net_cpu_s
        cpu_text = f"{net_cpu_s / n * 1000:.2f}" if cpu > 0 else "?"
        print(f"계정\t{user}\t{c / n:.2f}\t{net_c / n:.2f}\t{t / n * 1000:.2f}\t{cpu_text}", file=stream)
    mysql = net_cpu.get("mysql")
    cpu_known = any(load_users[u][2] > 0 for u in load_users)
    if not cpu_known:
        print("MySQL\t문장 CPU 를 모으지 못했다(SUM_CPU_TIME 이 모두 0, events_statements_cpu consumer 꺼짐): 미판정",
              file=stream)
    elif mysql:
        inside = stmt_cpu / n * 1000
        print(f"MySQL\tnet {mysql:.2f}ms/주문 = 문장 CPU {inside:.2f}ms({inside / mysql:.0%}) + 문장 밖 "
              f"{mysql - inside:.2f}ms({(mysql - inside) / mysql:.0%})", file=stream)

    print(f"digest\tschema\t건/주문\tCPU ms/주문\tMySQL net 대비\t서버 ms/주문\t문장", file=stream)
    for r in tsv(out / "load" / "by-digest.tsv")[:TOP]:
        cpu = int(r["SUM_CPU_TIME"]) / PS / n * 1000
        share = f"{cpu / mysql:.0%}" if mysql and cpu_known else "?"
        cpu_text = f"{cpu:.3f}" if cpu_known else "?"
        print(f"digest\t{r['SCHEMA_NAME']}\t{int(r['COUNT_STAR']) / n:.2f}\t{cpu_text}\t{share}\t"
              f"{int(r['SUM_TIMER_WAIT']) / PS / n * 1000:.3f}\t{r['DIGEST_TEXT'][:160]}", file=stream)

    if gke:
        remote = gke_statements(gke)
        print("대조\tuser\t로컬 문장/주문(gross)\tGKE 문장/주문\t차이\t판정", file=stream)
        for user in sorted(set(remote) | set(load_users)):
            local = load_users[user][0] / n if user in load_users else None
            far = remote[user] / GKE_ORDERS if user in remote else None
            if local is None or far is None:
                print(f"대조\t{user}\t{fmt(local)}\t{fmt(far)}\t?\t?", file=stream)
                continue
            gap = (local - far) / far
            print(f"대조\t{user}\t{local:.2f}\t{far:.2f}\t{gap:+.0%}\t{'차이' if abs(gap) > GAP else '같음'}",
                  file=stream)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("out")
    p.add_argument("--gke")
    a = p.parse_args(argv)
    return report(a.out, a.gke, sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
