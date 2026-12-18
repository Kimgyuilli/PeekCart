#!/usr/bin/env python3
"""D-128 P4 판정 (docs/plans/D-128.md §4). 규칙과 경계는 계획서 §4.4 와 같고 세션 중에 바꾸지 않는다.

d078-s3-run.sh 의 run 원자료로 네 가지를 낸다.

  R1 k6 동안 밀린 group · 파티션    파티션 lag(유입 끝) ÷ 그 파티션 유입률 > 5초면 밀림
  R2 리스너 처리 상한 대 유입        Σ 소비 스레드 1000 ÷ 성공 1건당 리스너 시간(실패 시도 포함) < RPS 면 리스너 시간이 상한
  R3 Pod 간 차이                   느린 Pod(가장 빠른 Pod 의 1.5배 이상)와 빠른 Pod 가 노드 · 스로틀 · PSI · 실패 · DB 시간으로 갈리나
  R4 레코드당 주기 분해             스레드 주기 = 리스너 밖 + DB 서버(커밋 · 잠금 · 그 밖) + 네트워크(문장 수 × 왕복) + 나머지

주기는 두 가지다. Pod 주기는 밀린 구간에서 Pod 가 레코드 하나를 소비하는 벽시계 시간이고 lag 을 정한다(가장 느린 Pod).
스레드 주기는 스레드 하나가 레코드 하나에 쓴 시간이다. 리스너 · DB · 네트워크 값이 레코드당 스레드 시간이라 분해 · 로컬 대비
초과 · 경합 몫은 스레드 주기로 계산한다(로컬 P3 는 단일 스레드). 일하는 스레드가 하나면(min(스레드 수, 파티션 수) = 1) Pod
주기와 같다. 그 스레드는 맡은 파티션 중 하나만 밀려도 바쁘다. 둘 이상이면 Pod 의 파티션이 하나하나 모두 R1 경계를 넘은 구간의
Pod 주기 × min(스레드 수, 파티션 수)다. 파티션과 스레드의 대응을 몰라도 그 구간에는 스레드가 모두 바쁘다. 파티션 lag 의 합으로
보면 한 파티션만 밀려 스레드 하나가 노는 구간이 섞여 스레드 주기가 부푼다.

커밋(fsync) 확인 신호는 커밋 1회 기준이다. redo · binlog sync 평균의 합을 그 Pod 의 커밋 1회 서버 시간(커밋 시간 ÷ 커밋 수)과
견준다. 레코드당 커밋 시간과 견주면 레코드당 커밋 수(outbox 발행 사이클이 섞여 1보다 크다)만큼 신호가 작아진다(D-128 §5.1 결정 3).
경합 몫은 contend 와 spread 의 주기 차가 contend 초과에서 차지하는 비율이다. ADR-0051 전에는 재시도 대기, 뒤에는 같은 상품의 행
잠금 대기다.

    python3 -B loadtest/scripts/d128-judge.py [--rps 170] <run 접두사>...   (예: loadtest/reports/<날짜>/s3/c0/c1)

run 이름이 c 로 시작하면 contend, s 로 시작하면 spread 로 묶어 마지막에 모드별 요약을 낸다.
읽지 못한 값은 0 이 아니라 '?' 이고 판정에 쓰지 않는다(미판정).
"""
import argparse
import collections
import statistics
import sys
from pathlib import Path

TOPICS = ("order.created", "stock.reservation.result")
BACKLOG_LIMIT_S = 5.0        # R1: 유입 끝에 남은 lag 이 이 초 수의 유입을 넘으면 밀림
SLOW_RATIO = 1.5             # R3: 가장 빠른 Pod 의 이 배수 이상이면 느린 Pod
MAX_SAMPLE_GAP_S = 15        # 무효: 유입 구간 안의 lag 표본 간격이 이보다 길다
MIN_SATURATED_S = 20         # R4: 밀린 상태로 이만큼은 관찰해야 주기를 낸다
MAIN_SHARE, SUB_SHARE = 0.5, 0.2
FSYNC_SHARE = 0.5           # 확인 신호: redo · binlog sync 평균의 합 ≥ 커밋 1회 서버 시간의 50%
SYNC_FILES = ("innodb_log_file", "binlog")
PRODUCT = "product-svc-order-created-group"
# 로컬 P3 실측(docs/plans/D-128.audit.md, 단일 스레드 1,500건). 주기는 초당 85.6건의 역수다.
LOCAL = {PRODUCT: {"cycle": 1000 / 85.6, "listener": 11.57, "db": 3.64, "commit": 1.31}}
COMPONENTS = (("out", "리스너 밖(오프셋 커밋 · 재시도 대기)"), ("commit", "커밋(fsync)"), ("lock", "잠금 대기"),
              ("server", "DB 서버 처리(MySQL CPU)"), ("net", "네트워크 왕복"), ("rest", "Pod 쪽(CPU 제한 · 경합 · GC)"))


def num(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def rows(path):
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t") if lines else []
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line]


def fmt(value, digits=2):
    return "?" if value is None else f"{value:.{digits}f}"


def median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


class Run:
    def __init__(self, prefix, rps):
        self.prefix, self.rps = Path(prefix), rps
        self.name = self.prefix.name
        self.mode = {"c": "contend", "s": "spread"}.get(self.name[:1], "?")
        self.pods, self.pods_after = self.load_pods("before"), self.load_pods("after")
        self.lag = self.load_lag()
        self.window = self.load_window()
        self.listeners = self.load_listeners()
        cpu = rows(self.file("cpu.tsv"))
        self.services = {row["pod"]: row["service"] for row in cpu}
        self.cpu = self.deltas(cpu, ("pod",), ("usage_usec", "nr_periods", "nr_throttled", "psi_some_usec", "epoch"),
                               uid=True)
        self.node_cpu = self.load_node_cpu(cpu)
        self.ps = self.load_ps()
        self.rtt = self.load_rtt()

    def file(self, suffix):
        return self.prefix.parent / f"{self.name}-{suffix}"

    def load_pods(self, stage):
        """pods.txt 의 한 블록: Pod 이름 -> (노드, IP, UID, 재시작 수)."""
        pods, header, inside = {}, None, False
        path = self.file("pods.txt")
        for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
            if line.startswith("## "):
                inside, header = line.split()[1] == stage, None
                continue
            if not inside:
                continue
            fields = line.split()
            if header is None:
                header = fields
                continue
            row = dict(zip(header, fields))
            pods[row.get("NAME")] = (row.get("NODE"), row.get("IP"), row.get("UID"), row.get("RESTARTS"))
        return pods

    def invalid(self):
        """무효 사유(계획서 §4.5). 빈 목록이면 유효다."""
        reasons = []
        times = {}
        path = self.file("times.tsv")
        for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
            key, _, value = line.partition("\t")
            times[key] = value
        if times.get("k6_exit") == "99":
            reasons.append("k6 부하 판정 무효")
        if self.window is None:
            reasons.append("유입 구간 없음")
        else:
            epochs = [e for e in self.lag if self.window[0] <= e <= self.window[1]]
            gap = max((b - a for a, b in zip(epochs, epochs[1:])), default=0)
            if gap > MAX_SAMPLE_GAP_S:
                reasons.append(f"lag 표본 간격 {gap}초")
        if not self.pods or any(self.pods_after.get(name, (None,) * 4)[2:] != value[2:]
                                for name, value in self.pods.items()):
            reasons.append("Pod 교체 · 재시작(또는 Pod 기록 없음)")
        return reasons

    def load_lag(self):
        samples = collections.defaultdict(dict)
        for row in rows(self.file("lag-partitions.tsv")):
            if row.get("topic") not in TOPICS:
                continue
            samples[int(row["epoch"])][(row["group"], row["topic"], int(row["partition"]))] = (
                num(row["current"]), int(row["log_end"]), int(row["lag"]), row.get("host", "-"))
        return dict(sorted(samples.items()))

    def load_window(self):
        """유입 구간: order.created 의 log_end 합이 늘어난 마지막 표본과, 처음 늘기 직전 표본."""
        totals = []
        for epoch, sample in self.lag.items():
            ends = {}
            for (_, topic, partition), value in sample.items():
                if topic == "order.created":
                    ends[partition] = max(ends.get(partition, 0), value[1])
            if ends:
                totals.append((epoch, sum(ends.values())))
        grew = [i for i in range(1, len(totals)) if totals[i][1] > totals[i - 1][1]]
        if not grew:
            return None
        return totals[grew[0] - 1][0], totals[grew[-1]][0]

    def load_listeners(self):
        """(서비스, Pod, 리스너) -> {success: (건, 초), failure: (건, 초)}. '?' 행은 None."""
        result = collections.defaultdict(dict)
        for row in rows(self.file("listener.tsv")):
            if row["pod"] == "*":
                continue
            records, seconds = num(row["records"]), num(row["seconds"])
            result[(row["service"], row["pod"], row["listener"])][row["result"]] = (
                None if records is None or seconds is None else (records, seconds))
        return result

    @staticmethod
    def deltas(table, key_fields, value_fields, uid=False, absent_before_zero=False):
        """before/after 행의 차분. 한쪽이 없거나 '?' 이거나 UID 가 다르면 None.

        absent_before_zero: before 행이 없으면 0 에서 시작한 것으로 본다. 수집이 0 인 행을 남기지 않는 원값(performance_schema
        계정 요약, COUNT_STAR > 0)에만 쓴다. run 중에 처음 생긴 문장 종류(rollback 등)가 그 Pod 의 DB 값 전체를 모름으로 만들지 않게 한다.
        """
        staged = collections.defaultdict(dict)
        for row in table:
            staged[tuple(row[k] for k in key_fields)][row["stage"]] = row
        result = {}
        for key, stages in staged.items():
            before, after = stages.get("before"), stages.get("after")
            if not before and after and absent_before_zero:
                before = {field: "0" for field in value_fields}
            if not before or not after or (uid and before.get("uid") != after.get("uid")):
                result[key] = {field: None for field in value_fields}
                continue
            result[key] = {}
            for field in value_fields:
                b, a = num(before.get(field)), num(after.get(field))
                result[key][field] = None if b is None or a is None else a - b
        return result

    def load_ps(self):
        table = rows(self.file("ps.tsv"))
        unknown = {row["stage"] for row in table if row["kind"] == "?"}
        stages = {row["stage"] for row in table}
        if unknown or not {"before", "after"} <= stages:
            return None
        return self.deltas(table, ("kind", "user", "host", "event"), ("count", "timer_ps", "lock_ps"), absent_before_zero=True)

    def load_rtt(self):
        samples = collections.defaultdict(list)
        for row in rows(self.file("rtt.tsv")):
            if row["stage"] == "load" and row["target"] == "mysql":
                samples[row["pod"]].append(num(row["usec"]))
        return {pod: (None if None in values else statistics.median(values) / 1000) for pod, values in samples.items()}

    # ---- R1 ----
    def partitions(self):
        """(group, topic, partition) -> 유입률, 유입 끝 lag, 밀린 초, 판정, 호스트 집합."""
        if self.window is None:
            return {}
        start, end = self.window
        first, last = self.lag[start], self.lag[end]
        result = {}
        for key in sorted(set(first) & set(last)):
            inflow = (last[key][1] - first[key][1]) / (end - start)
            lag_end = last[key][2]
            hosts = {sample[key][3] for epoch, sample in self.lag.items() if epoch >= start and key in sample}
            backlog = lag_end / inflow if inflow > 0 else None
            verdict = "유입 없음" if backlog is None else ("밀림" if backlog > BACKLOG_LIMIT_S else "따라감")
            result[key] = {"inflow": inflow, "lag_end": lag_end, "backlog": backlog, "verdict": verdict, "hosts": hosts}
        return result

    def pod_of(self, host):
        for name, (_, ip, *_rest) in self.pods.items():
            if ip and ip == host:
                return name
        return None

    # ---- R2 · R4 재료 ----
    def threads(self, group):
        """그 group 의 리스너 스레드: (서비스, Pod, 이름) -> 성공 1건당 시간(ms, 실패 시도 포함), 성공 ms, 성공 건, 실패 건."""
        result = {}
        for (service, pod, name), results in self.listeners.items():
            if not name.startswith(group + "-") or not name[len(group) + 1:].isdigit():
                continue
            success, failure = results.get("success"), results.get("failure", (0.0, 0.0))
            if success is None or failure is None:
                result[(service, pod, name)] = None
                continue
            if success[0] <= 0:
                continue
            result[(service, pod, name)] = {"m": (success[1] + failure[1]) / success[0] * 1000,
                                            "m_success": success[1] / success[0] * 1000,
                                            "records": success[0], "failures": failure[0]}
        return result

    def saturated(self, keys, parts, each=False):
        """그 Pod 가 밀려 있던 구간에서 낸 레코드당 주기(ms)와 정지 비율. 밀려 있다 = 앞뒤 표본 모두 Pod 파티션 lag 합이
        R1 경계(파티션 유입률 × 5초의 합)를 넘는다. 따라가는 consumer 도 처리 중인 레코드만큼 lag 이 0 보다 크게 찍히므로
        0 을 경계로 쓰면 유입률의 역수를 주기로 읽는다. each 면 파티션마다 자기 경계를 넘어야 밀린 구간이다(스레드 주기)."""
        limits = {k: BACKLOG_LIMIT_S * parts[k]["inflow"] for k in keys}
        limit = sum(limits.values())
        epochs = [e for e in self.lag if e >= self.window[0]]
        busy = moved = stalled = 0.0

        def behind(epoch):
            if each:
                return all(self.lag[epoch][k][2] > limits[k] for k in keys)
            return sum(self.lag[epoch][k][2] for k in keys) > limit

        for a, b in zip(epochs, epochs[1:]):
            if limit <= 0 or not all(k in self.lag[a] and k in self.lag[b] for k in keys):
                continue
            if not behind(a) or not behind(b):
                continue
            if any(self.lag[a][k][0] is None or self.lag[b][k][0] is None for k in keys):
                continue
            progress = sum(self.lag[b][k][0] - self.lag[a][k][0] for k in keys)
            busy += b - a
            moved += progress
            stalled += (b - a) if progress == 0 else 0
        if busy < MIN_SATURATED_S or moved <= 0:
            return None, (stalled / busy if busy else None)
        return busy / moved * 1000, stalled / busy

    def db(self, pod):
        """그 Pod(계정 host = Pod IP)의 문장 수 · 서버 · 커밋 · 잠금 시간(ms) 차분."""
        ip = self.pods.get(pod, (None, None))[1]
        if self.ps is None or not ip:
            return None
        found = [(event, v) for (kind, _, host, event), v in self.ps.items() if kind == "stmt" and host == ip]
        if not found or any(None in v.values() for _, v in found):
            return None
        return {"count": sum(v["count"] for _, v in found),
                "server": sum(v["timer_ps"] for _, v in found) / 1e9,
                "commit": sum(v["timer_ps"] for e, v in found if e == "statement/sql/commit") / 1e9,
                "commits": sum(v["count"] for e, v in found if e == "statement/sql/commit"),
                "lock": sum(v["lock_ps"] for _, v in found) / 1e9}

    def pod_records(self, pod):
        """그 Pod 의 모든 리스너 성공 건수(DB 계정은 Pod 단위라 레코드당 DB 시간의 분모)."""
        total = 0.0
        for (_, owner, _), results in self.listeners.items():
            if owner == pod and results.get("success"):
                total += results["success"][0]
        return total

    @staticmethod
    def load_node_cpu(cpu):
        """노드별 부하 구간(load_start~load_end) 평균 코어 합과 Pod 수. 한 Pod 라도 값을 모르면 그 노드의 합은 None 이다.

        노드 크기를 정한 결정(ADR-0054)이 노드 단위로 맞는지 본다. 러너가 CPU 를 뜨는 Pod 만 들어가므로 시스템 Pod 몫은 빠진다.
        """
        staged = collections.defaultdict(dict)
        for row in cpu:
            if row["stage"] in ("load_start", "load_end"):
                staged[row["pod"]][row["stage"]] = row
        nodes = {}
        for stages in staged.values():
            start, end = stages.get("load_start"), stages.get("load_end")
            node = (end or start)["node"]
            total, pods = nodes.get(node, (0.0, 0))
            values = [num(r.get(k)) if r else None for r in (start, end) for k in ("usage_usec", "epoch")]
            if None in values or start["uid"] != end["uid"] or values[3] <= values[1]:
                total = None
            elif total is not None:
                total += (values[2] - values[0]) / ((values[3] - values[1]) * 1e6)
            nodes[node] = (total, pods + 1)
        return nodes

    def cpu_ratios(self, pod):
        delta = self.cpu.get((pod,))
        if not delta:
            return None, None
        periods, throttled, psi, wall = (delta[k] for k in ("nr_periods", "nr_throttled", "psi_some_usec", "epoch"))
        throttle = throttled / periods if periods and throttled is not None else None
        pressure = psi / (wall * 1e6) if psi is not None and wall else None
        return throttle, pressure

    def syncs(self):
        """redo · binlog 파일 sync 의 run 동안 횟수와 평균(ms). 읽지 못하면 None."""
        if self.ps is None:
            return {}
        result = {}
        for (kind, _, _, event), v in self.ps.items():
            if kind == "file" and None not in v.values():
                result[event.rsplit("/", 1)[-1]] = (v["count"], v["timer_ps"] / 1e9 / v["count"] if v["count"] else None)
        return result

    def groups(self):
        parts = self.partitions()
        result = {}
        for group in sorted({k[0] for k in parts}):
            keys = [k for k in parts if k[0] == group]
            inflow = sum(parts[k]["inflow"] for k in keys)
            behind = [k for k in keys if parts[k]["verdict"] == "밀림"]
            hosts = {k: parts[k]["hosts"] for k in keys}
            rebalanced = any(len(h) != 1 or "-" in h for h in hosts.values())
            threads = self.threads(group)
            known = None not in threads.values() and bool(threads)
            capacity = sum(1000 / t["m"] for t in threads.values()) if known else None
            if rebalanced or capacity is None:
                r2 = "미판정(재할당)" if rebalanced else "미판정(리스너 값 없음)"
            elif capacity < self.rps:
                r2 = "리스너 시간이 상한"
            elif behind:
                r2 = "리스너 밖이 상한"
            else:
                r2 = "상한 아님"
            projected = (len(keys) * 1000 / median([t["m"] for t in threads.values()])) if known else None
            pods = {}
            if not rebalanced and known:
                by_pod = collections.defaultdict(list)
                for key, host in hosts.items():
                    by_pod[self.pod_of(next(iter(host)))].append(key)
                for (_, pod, _), thread in threads.items():
                    pods.setdefault(pod, {"threads": [], "partitions": by_pod.get(pod, [])})["threads"].append(thread)
                for pod, info in pods.items():
                    info.update(self.decompose(pod, info, parts))
            result[group] = {"inflow": inflow, "behind": behind, "partitions": keys, "rebalanced": rebalanced,
                             "capacity": capacity, "projected": projected, "r2": r2, "pods": pods,
                             "r3": self.spread(pods) if pods else None}
        return result, parts

    def decompose(self, pod, info, parts):
        threads = info["threads"]
        success = sum(t["records"] for t in threads)
        m = sum(t["m"] * t["records"] for t in threads) / success
        m_success = sum(t["m_success"] * t["records"] for t in threads) / success
        cycle, stall = self.saturated(info["partitions"], parts) if info["partitions"] else (None, None)
        busy_threads = min(len(threads), len(info["partitions"]))
        if busy_threads == 1:
            all_busy = cycle
        else:
            all_busy = self.saturated(info["partitions"], parts, each=True)[0] if info["partitions"] else None
        db, records = self.db(pod), self.pod_records(pod)
        throttle, pressure = self.cpu_ratios(pod)
        node = self.pods.get(pod, (None, None))[0]
        out = {"m": m, "m_success": m_success, "cycle": cycle, "thread_count": len(threads),
               "thread_cycle": None if all_busy is None else all_busy * busy_threads,
               "stall": stall, "failures": sum(t["failures"] for t in threads),
               "node": node, "throttle": throttle, "psi": pressure, "mixed": records > success * 1.05}
        rtt = self.rtt.get(pod)
        if db and records:
            out.update({k: db[k] / records for k in ("server", "commit", "lock")})
            out["stmts"] = db["count"] / records
            out["commit_once"] = db["commit"] / db["commits"] if db["commits"] else None
            out["net"] = out["stmts"] * rtt if rtt is not None else None
        out["rtt"] = rtt
        return out

    @staticmethod
    def spread(pods):
        values = {pod: info["m_success"] for pod, info in pods.items()}
        fastest = min(values.values())
        slow = {p for p, v in values.items() if v >= fastest * SLOW_RATIO}
        fast = set(values) - slow
        result = {"ratio": max(values.values()) / fastest, "slow": slow, "fast": fast}
        if not slow or len(values) < 2:
            result["verdict"] = "차이 없음"
            return result
        result["verdict"] = "차이 있음"
        nodes = {p: pods[p]["node"] for p in values}
        if None in nodes.values() or "?" in nodes.values():
            result["node"] = "모름"
        else:
            result["node"] = "같이 움직임" if not {nodes[p] for p in slow} & {nodes[p] for p in fast} else "아님"
        for field in ("throttle", "psi", "failures", "server"):
            x = {p: pods[p].get(field) for p in values}
            if None in x.values():
                result[field] = "모름"
            else:
                result[field] = "같이 움직임" if min(x[p] for p in slow) > max(x[p] for p in fast) else "아님"
        return result


def excess(group, pod):
    """로컬 P3(단일 스레드) 대비 레코드당 초과(ms)를 성분별로 나눈다. 성분 합 = 스레드 주기 - 로컬 주기."""
    ref = LOCAL.get(group)
    needed = ("thread_cycle", "m", "server", "commit", "lock", "net")
    if not ref or any(pod.get(k) is None for k in needed):
        return None
    k, m, d, c, lock, net = (pod[x] for x in needed)
    return {"out": (k - m) - (ref["cycle"] - ref["listener"]), "commit": c - ref["commit"], "lock": lock,
            "server": (d - c - lock) - (ref["db"] - ref["commit"]), "net": net,
            "rest": (m - d - net) - (ref["listener"] - ref["db"]), "total": k - ref["cycle"]}


def commit_signal(syncs, commit_once):
    """커밋(fsync) 확인 신호: (redo · binlog sync 평균의 합, 그 합 ÷ 커밋 1회 서버 시간, 판정). 읽지 못하면 판정은 '?'."""
    averages = [syncs.get(name, (None, None))[1] for name in SYNC_FILES]
    if None in averages or not commit_once:
        return None, None, "?"
    total = sum(averages)
    share = total / commit_once
    return total, share, "fsync 확인" if share >= FSYNC_SHARE else "신호 없음"


def causes(parts):
    if not parts or parts["total"] <= 0:
        return "초과 없음"
    shares = {name: parts[name] / parts["total"] for name, _ in COMPONENTS}
    main = [label for name, label in COMPONENTS if shares[name] >= MAIN_SHARE]
    sub = [label for name, label in COMPONENTS if SUB_SHARE <= shares[name] < MAIN_SHARE]
    text = " · ".join(f"{name} {shares[name]:.0%}" for name, _ in COMPONENTS)
    return f"주 원인 {main[0] if main else '없음(복합)'}; 부 원인 {', '.join(sub) or '없음'} ({text})"


def report(run, out):
    groups, parts = run.groups()
    reasons = run.invalid()
    print(f"## {run.name} ({run.mode}) {'무효: ' + ', '.join(reasons) if reasons else '유효'}", file=out)
    if run.window is None:
        print("유입 구간 없음(order.created log_end 가 늘지 않음): 미판정", file=out)
        return groups
    start, end = run.window
    print(f"유입 구간 {start}~{end} ({end - start}초)", file=out)
    print("R1\tgroup\ttopic\tpartition\tpod\t유입/s\tlag(끝)\t밀린 초\t판정", file=out)
    for (group, topic, partition), p in parts.items():
        pod = ",".join(sorted(run.pod_of(h) or h for h in p["hosts"]))
        print(f"R1\t{group}\t{topic}\t{partition}\t{pod}\t{p['inflow']:.1f}\t{p['lag_end']}\t{fmt(p['backlog'], 1)}\t"
              f"{p['verdict']}", file=out)
    print(f"R2\tgroup\t유입/s\t스레드\t상한/s\t파티션 수 스레드 상한/s\t판정(RPS {run.rps:g})", file=out)
    for group, g in groups.items():
        threads = sum(len(info["threads"]) for info in g["pods"].values()) or "?"
        print(f"R2\t{group}\t{g['inflow']:.1f}\t{threads}\t{fmt(g['capacity'], 1)}\t{fmt(g['projected'], 1)}\t{g['r2']}",
              file=out)
    print("R4\tgroup\tpod\tnode\tPod 주기\t스레드\t스레드 주기\t리스너\t리스너 밖\t정지 비율\t실패\tDB 서버\t커밋\t커밋 1회\t잠금\t문장\t왕복\t"
          "네트워크\t스로틀\tPSI", file=out)
    for group, g in groups.items():
        for pod, p in sorted(g["pods"].items()):
            cycle, m = p["thread_cycle"], p["m"]
            print(f"R4\t{group}\t{pod}{' (다른 리스너 섞임)' if p['mixed'] else ''}\t{p['node']}\t{fmt(p['cycle'])}\t"
                  f"{p['thread_count']}\t{fmt(cycle)}\t{fmt(m)}\t"
                  f"{fmt(None if cycle is None else cycle - m)}\t{fmt(p['stall'])}\t{p['failures']:g}\t"
                  f"{fmt(p.get('server'))}\t{fmt(p.get('commit'))}\t{fmt(p.get('commit_once'))}\t{fmt(p.get('lock'))}\t"
                  f"{fmt(p.get('stmts'), 1)}\t"
                  f"{fmt(p['rtt'], 3)}\t{fmt(p.get('net'))}\t{fmt(p['throttle'], 3)}\t{fmt(p['psi'], 3)}", file=out)
    for pod, service in sorted(run.services.items()):
        if service in ("mysql", "kafka"):
            throttle, pressure = run.cpu_ratios(pod)
            print(f"자원\t{service}\t{pod}\t스로틀 {fmt(throttle, 3)}\tPSI {fmt(pressure, 3)}", file=out)
    for node, (cores, pods) in sorted(run.node_cpu.items()):
        print(f"노드\t{node}\t부하 구간 {fmt(cores)}코어\tPod {pods}개", file=out)
    syncs = run.syncs()
    print("파일 sync\t" + ("\t".join(f"{name} {count:g}회 평균 {fmt(avg, 3)}ms" for name, (count, avg) in sorted(syncs.items()))
                          or "?"), file=out)
    for group, g in groups.items():
        for pod, p in sorted(g["pods"].items()):
            total, share, verdict = commit_signal(syncs, p.get("commit_once"))
            print(f"커밋 확인\t{group}\t{pod}\tsync 합 {fmt(total, 3)}ms ÷ 커밋 1회 {fmt(p.get('commit_once'), 3)}ms = "
                  f"{'?' if share is None else f'{share:.0%}'}\t{verdict}", file=out)
    for group, g in groups.items():
        r3 = g["r3"]
        if r3 is None:
            print(f"R3\t{group}\t미판정({'재할당' if g['rebalanced'] else 'Pod 값 없음'})", file=out)
            continue
        if r3["verdict"] == "차이 없음":
            print(f"R3\t{group}\t차이 없음(최대/최소 {r3['ratio']:.2f})", file=out)
            continue
        moves = " · ".join(f"{name} {r3[name]}" for name in ("node", "throttle", "psi", "failures", "server"))
        print(f"R3\t{group}\t차이 있음(최대/최소 {r3['ratio']:.2f}, 느린 Pod {','.join(sorted(r3['slow']))})\t{moves}",
              file=out)
    return groups


def binding(groups, group):
    """그 run 에서 주기가 가장 긴 Pod(그 group 의 lag 을 정하는 Pod)."""
    pods = [p for p in groups.get(group, {}).get("pods", {}).values() if p["cycle"] is not None]
    return max(pods, key=lambda p: p["cycle"]) if pods else None


def summary(results, out):
    print("## 모드별 요약", file=out)
    by_mode = collections.defaultdict(list)
    for run, groups in results:
        reasons = run.invalid()
        if reasons:
            print(f"제외\t{run.name}\t{', '.join(reasons)}", file=out)
            continue
        by_mode[run.mode].append(groups)
    for mode, runs in sorted(by_mode.items()):
        names = sorted({g for groups in runs for g in groups})
        for group in names:
            behind = sum(1 for groups in runs if groups.get(group, {}).get("behind"))
            r2 = collections.Counter(groups[group]["r2"] for groups in runs if group in groups)
            print(f"요약\t{mode}\t{group}\tR1 밀림 {behind}/{len(runs)}\tR2 " +
                  ", ".join(f"{k} {v}" for k, v in sorted(r2.items())), file=out)
        pods = [binding(groups, PRODUCT) for groups in runs]
        parts = [excess(PRODUCT, p) for p in pods if p]
        if parts:
            med = {k: median([p[k] for p in parts]) for k in parts[0]}
            print(f"R4 요약\t{mode}\t{PRODUCT}\tPod 주기 중앙 {fmt(median([p['cycle'] for p in pods if p]))}ms\t"
                  f"스레드 주기 중앙 {fmt(median([p['thread_cycle'] for p in pods if p]))}ms "
                  f"(로컬 {LOCAL[PRODUCT]['cycle']:.2f})\t{causes(med)}", file=out)
        else:
            print(f"R4 요약\t{mode}\t{PRODUCT}\t미판정(분해 값 없음)", file=out)
    # 경합 몫은 레코드당 비용의 차이라 스레드 주기로 낸다(로컬 기준이 단일 스레드).
    cycles = {mode: median([p["thread_cycle"] for p in (binding(g, PRODUCT) for g in runs) if p])
              for mode, runs in by_mode.items()}
    contend, spread = cycles.get("contend"), cycles.get("spread")
    if contend is not None and spread is not None and contend > LOCAL[PRODUCT]["cycle"]:
        share = (contend - spread) / (contend - LOCAL[PRODUCT]["cycle"])
        print(f"경합 몫\t{PRODUCT}\t스레드 주기 contend {contend:.2f} - spread {spread:.2f} = {contend - spread:.2f}ms, "
              f"contend 초과의 {share:.0%}", file=out)
    else:
        print(f"경합 몫\t{PRODUCT}\t미판정(contend · spread 주기 중 하나가 없음)", file=out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--rps", type=float, default=170)
    parser.add_argument("runs", nargs="+")
    args = parser.parse_args(argv)
    results = []
    for prefix in args.runs:
        run = Run(prefix, args.rps)
        results.append((run, report(run, sys.stdout)))
    summary(results, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
