#!/usr/bin/env python3
"""d128-judge.py 합성 입력 검사 (docs/plans/D-128.md §4.4 · §4.5).

d078-s3-run.sh 와 같은 형식의 run 원자료를 만들어 R1~R4 와 모드 요약의 경계 · 결측 · 차분 부호를 본다.
"""
import importlib.util
import io
import math
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("d128_judge", SCRIPTS / "d128-judge.py")
judge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(judge)

PRODUCT = "product-svc-order-created-group"
PAYMENT = "payment-svc-order-created-group"
ORDER = "order-svc-stock-result-group"
EPOCHS = list(range(0, 305, 5))
LOAD = (100, 160)            # order.created 가 늘어나는 구간(표본 100 은 늘기 직전)
PER_STEP = 280               # 파티션당 5초 유입(초당 56건)

# Pod 이름 -> (노드, IP, 파티션, 5초당 소비(파티션마다. {파티션: 값} 이면 파티션별), 성공 ms, 실패 건, 스로틀 비율, PSI total 차분, DB ms/건, 왕복 µs)
PODS = {
    "product-a": ("n2", "10.0.0.1", [0], None, 8.0, 0, 0.0, 1_000_000, 3.0, 250),
    "product-b": ("n1", "10.0.0.2", [1], 100, 12.0, 0, 0.1, 2_000_000, 2.9, 250),
    "product-c": ("n1", "10.0.0.3", [2], 90, 13.0, 0, 0.2, None, 3.5, 250),
}


def log_end(epoch):
    steps = min(max((epoch - LOAD[0]) // 5, 0), (LOAD[1] - LOAD[0]) // 5)
    return 1000 + steps * PER_STEP


def consumed(epoch, per_step):
    """5초마다 per_step 씩 따라가되 log_end 를 넘지 않는다. per_step None 은 늘 따라감(부하 중 lag 20)."""
    if per_step is None:
        return log_end(epoch) - (20 if LOAD[0] < epoch <= LOAD[1] else 0)
    current = 1000
    for e in EPOCHS[1:]:
        if e > epoch:
            break
        current = min(current + per_step, log_end(e)) if log_end(e) > current else current
    return current


class RunBuilder:
    def __init__(self, directory, name="s1", pods=PODS, payment_per_step=130, hosts=None):
        self.prefix = Path(directory) / name
        self.pods, self.payment_per_step = pods, payment_per_step
        self.hosts = hosts or {}

    def write(self, suffix, text):
        (self.prefix.parent / f"{self.prefix.name}-{suffix}").write_text(text)

    def build(self, ps_unknown=False, rtt_value=None, with_ip=True, k6_exit=0, restarted=None, drop_epochs=()):
        lines = ["epoch\tgroup\ttopic\tpartition\tcurrent\tlog_end\tlag\thost"]
        for epoch in (e for e in EPOCHS if e not in drop_epochs):
            for pod, (_, ip, partitions, per_step, *_rest) in self.pods.items():
                for partition in partitions:
                    host = self.hosts.get((partition, epoch), ip)
                    step = per_step.get(partition) if isinstance(per_step, dict) else per_step
                    cur, end = consumed(epoch, step), log_end(epoch)
                    lines.append(f"{epoch}\t{PRODUCT}\torder.created\t{partition}\t{cur}\t{end}\t{end - cur}\t{host}")
            for partition in range(3):
                cur, end = consumed(epoch, self.payment_per_step), log_end(epoch)
                lines.append(f"{epoch}\t{PAYMENT}\torder.created\t{partition}\t{cur}\t{end}\t{end - cur}\t10.0.0.9")
                stock = 500 + epoch
                lines.append(f"{epoch}\t{ORDER}\tstock.reservation.result\t{partition}\t{stock}\t{stock}\t0\t10.0.0.8")
                lines.append(f"{epoch}\tsome-dlq-group\torder.created.dlq\t{partition}\t0\t{epoch}\t{epoch}\t-")
        self.write("lag-partitions.tsv", "\n".join(lines) + "\n")
        self.write("times.tsv", f"t0\t0\nt1\t160\nt_outbox0\t170\nt_full\t300\nk6_exit\t{k6_exit}\n")
        header = "NAME UID NODE IP RESTARTS LAST_REASON" if with_ip else "NAME UID NODE RESTARTS LAST_REASON"
        rows = [f"{pod} uid-{pod} {v[0]}{' ' + v[1] if with_ip else ''} 0 <none>" for pod, v in self.pods.items()]
        rows += [f"payment-x uid-payment-x n1{' 10.0.0.9' if with_ip else ''} 0 <none>",
                 f"order-y uid-order-y n2{' 10.0.0.8' if with_ip else ''} 0 <none>"]
        after = [row.replace(" 0 <none>", " 1 Error") if restarted and row.startswith(restarted + " ") else row
                 for row in rows]
        self.write("pods.txt", "## before 0\n" + header + "\n" + "\n".join(rows) + "\n## after 300\n" + header + "\n"
                   + "\n".join(after) + "\n")
        listener = ["service\tpod\tlistener\tresult\trecords\tseconds\tmean_ms"]
        ps = ["stage\tepoch\tkind\tuser\thost\tevent\tcount\ttimer_ps\tlock_ps"]
        cpu = ["stage\tepoch\tservice\tpod\tuid\tnode\tusage_usec\tthrottled_usec\tnr_periods\tnr_throttled\tpsi_some_usec"]
        rtt = ["stage\tepoch\tservice\tpod\ttarget\tusec"]
        for pod, (node, ip, _, _, ms, failures, throttle, psi, db_ms, rtt_us) in self.pods.items():
            records = 3360
            listener.append(f"product-service\t{pod}\t{PRODUCT}-0\tsuccess\t{records}\t{records * ms / 1000}\t{ms}")
            if failures:
                listener.append(f"product-service\t{pod}\t{PRODUCT}-0\tfailure\t{failures}\t{failures * 0.02}\t20")
            for stage, scale in (("before", 0), ("after", 1)):
                count, timer = 100 + scale * records * 10, 10**12 + scale * int(records * db_ms * 1e9)
                commit, lock = scale * int(records * 1.5 * 1e9), scale * int(records * 0.5 * 1e9)
                ps.append(f"{stage}\t0\tstmt\tpeekcart_product\t{ip}\tstatement/sql/update\t{count}\t{timer - commit}\t{lock}")
                ps.append(f"{stage}\t0\tstmt\tpeekcart_product\t{ip}\tstatement/sql/commit\t{scale * records}\t{commit}\t0")
                periods = 1000 + scale * 3000
                cpu.append(f"{stage}\t{scale * 300}\tproduct-service\t{pod}\tuid-{pod}\t{node}\t0\t0\t{periods}\t"
                           f"{int(scale * 3000 * throttle)}\t{'?' if psi is None else scale * psi}")
            for value in ((rtt_value or rtt_us) - 50, rtt_value or rtt_us, (rtt_value or rtt_us) + 50):
                rtt.append(f"load\t130\tproduct-service\t{pod}\tmysql\t{value}")
            rtt.append(f"before\t0\tproduct-service\t{pod}\tmysql\t9999")
        listener.append(f"payment-service\tpayment-x\t{PAYMENT}-0\tsuccess\t10080\t131.04\t13")
        listener.append(f"order-service\torder-y\t{ORDER}-0\tsuccess\t10080\t50.4\t5")
        listener.append(f"product-service\t*\t{PRODUCT}-0\tsuccess\t10080\t110\t10.9")
        for stage, scale in (("before", 0), ("after", 1)):
            ps.append(f"{stage}\t0\tfile\t-\t-\twait/io/file/sql/binlog\t{scale * 1000}\t{scale * 2 * 10**12}\t0")
            ps.append(f"{stage}\t0\tfile\t-\t-\twait/io/file/innodb/innodb_log_file\t{scale * 1000}\t{scale * 6 * 10**11}\t0")
            cpu.append(f"{stage}\t{scale * 300}\tmysql\tmysql-1\tuid-m\tn1\t0\t0\t{1000 + scale * 3000}\t{scale * 300}\t0")
        if ps_unknown:
            ps.append("after\t0\t?\t?\t?\t?\t?\t?\t?")
        self.write("listener.tsv", "\n".join(listener) + "\n")
        self.write("ps.tsv", "\n".join(ps) + "\n")
        self.write("cpu.tsv", "\n".join(cpu) + "\n")
        self.write("rtt.tsv", "\n".join(rtt) + "\n")
        return self.prefix


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="d128-judge-")
        self.addCleanup(self.tmp.cleanup)

    def run_of(self, rps=170, **kwargs):
        builder_args = {k: kwargs.pop(k) for k in ("name", "pods", "payment_per_step", "hosts") if k in kwargs}
        prefix = RunBuilder(self.tmp.name, **builder_args).build(**kwargs)
        return judge.Run(prefix, rps)

    def test_r1_window_and_backlog(self):
        run = self.run_of()
        self.assertEqual(run.window, LOAD)
        groups, parts = run.groups()
        self.assertEqual(parts[(PRODUCT, "order.created", 0)]["verdict"], "따라감")   # lag 20, 0.36초
        self.assertEqual(parts[(PRODUCT, "order.created", 1)]["verdict"], "밀림")
        self.assertAlmostEqual(parts[(PRODUCT, "order.created", 1)]["backlog"], (4360 - 2200) / 56)
        self.assertEqual(parts[(ORDER, "stock.reservation.result", 0)]["verdict"], "따라감")
        self.assertNotIn("some-dlq-group", groups)
        self.assertEqual(groups[ORDER]["behind"], [])

    def test_r1_boundary_is_five_seconds(self):
        # 부하 끝 lag 을 정확히 5초(280건)로 두면 따라감, 281건이면 밀림이다.
        for lag, verdict in ((280, "따라감"), (281, "밀림")):
            with self.subTest(lag=lag):
                run = self.run_of()
                key = (PRODUCT, "order.created", 0)
                current, end, _, host = run.lag[LOAD[1]][key]
                run.lag[LOAD[1]][key] = (end - lag, end, lag, host)
                self.assertEqual(run.partitions()[key]["verdict"], verdict)

    def test_r2_listener_bound_and_outside_bound(self):
        groups, _ = self.run_of().groups()
        self.assertEqual(groups[PAYMENT]["r2"], "리스너 시간이 상한")            # 1000/13 = 76.9 < 170
        self.assertAlmostEqual(groups[PAYMENT]["capacity"], 1000 / 13)
        self.assertAlmostEqual(groups[PAYMENT]["projected"], 3 * 1000 / 13)
        self.assertEqual(groups[PRODUCT]["r2"], "리스너 밖이 상한")             # 125+83+77 ≥ 170 인데 밀림
        self.assertEqual(groups[ORDER]["r2"], "상한 아님")

    def test_concurrent_children_are_summed_per_pod(self):
        """동시성 2(ADR-0052 D2)면 한 Pod 에 `<group>-0` · `<group>-1` 타이머가 따로 남는다. 상한은 자식마다 더하고 R4 는
        Pod 로 묶는다. 같은 Pod 의 자식 둘은 IP 가 같아 재할당으로 읽지 않는다."""
        pods = {name: (node, ip, [i, i + 3], *rest) for i, (name, (node, ip, _, *rest)) in enumerate(PODS.items())}
        prefix = RunBuilder(self.tmp.name, pods=pods).build()
        with (prefix.parent / f"{prefix.name}-listener.tsv").open("a") as listener:
            for pod in pods:
                listener.write(f"product-service\t{pod}\t{PRODUCT}-1\tsuccess\t3360\t{3360 * 20 / 1000}\t20\n")
        groups, _ = judge.Run(prefix, 170).groups()
        product = groups[PRODUCT]
        self.assertEqual(len(product["partitions"]), 6)
        self.assertFalse(product["rebalanced"])
        self.assertAlmostEqual(product["capacity"], 1000 / 8 + 1000 / 12 + 1000 / 13 + 3 * 1000 / 20)
        self.assertEqual(len(product["pods"]["product-b"]["threads"]), 2)
        self.assertEqual(len(product["pods"]["product-b"]["partitions"]), 2)
        self.assertAlmostEqual(product["pods"]["product-b"]["m"], (12 + 20) / 2)

    def concurrent_product_b(self, per_step):
        """product-b 에 파티션 1 · 4 와 스레드 둘(`-0` 12ms, `-1` 20ms)을 둔다."""
        pods = dict(PODS, **{"product-b": PODS["product-b"][:2] + ([1, 4], per_step) + PODS["product-b"][4:]})
        prefix = RunBuilder(self.tmp.name, pods=pods).build()
        with (prefix.parent / f"{prefix.name}-listener.tsv").open("a") as listener:
            listener.write(f"product-service\tproduct-b\t{PRODUCT}-1\tsuccess\t3360\t{3360 * 20 / 1000}\t20\n")
        return judge.Run(prefix, 170).groups()[0][PRODUCT]["pods"]["product-b"]

    def test_thread_cycle_is_pod_cycle_times_busy_threads(self):
        """스레드 둘이 파티션 하나씩 밀린 채 일하면 Pod 는 5초에 200건(주기 25ms)을 내지만 스레드 하나는 레코드 하나에
        50ms 를 쓴다. 리스너 밖 · 로컬 대비 초과는 스레드 시간(리스너 평균 16ms)과 견줘야 음수가 나지 않는다(D-128 P6)."""
        b = self.concurrent_product_b(100)
        self.assertAlmostEqual(b["cycle"], 5 / 200 * 1000)
        self.assertEqual(b["thread_count"], 2)
        self.assertAlmostEqual(b["thread_cycle"], 5 / 100 * 1000)
        self.assertGreater(b["thread_cycle"] - b["m"], 0)
        parts = judge.excess(PRODUCT, b)
        self.assertAlmostEqual(parts["total"], 50 - judge.LOCAL[PRODUCT]["cycle"])
        self.assertAlmostEqual(sum(parts[name] for name, _ in judge.COMPONENTS), parts["total"])

    def test_thread_cycle_needs_every_partition_behind(self):
        """파티션 4 가 따라가면 그 스레드는 논다. lag 합으로는 Pod 가 밀려 있어도 스레드 주기를 내지 않는다.
        합 조건의 Pod 주기에 스레드 수를 곱하면 노는 스레드 몫만큼 스레드 주기가 부푼다."""
        b = self.concurrent_product_b({1: 100, 4: None})
        self.assertIsNotNone(b["cycle"])
        self.assertIsNone(b["thread_cycle"])
        self.assertIsNone(judge.excess(PRODUCT, b))

    def test_single_thread_with_many_partitions_keeps_pod_cycle(self):
        """스레드 하나가 파티션 셋을 맡으면 하나만 밀려도 그 스레드는 바쁘다. 스레드 주기는 Pod 주기와 같다(P4 의 order · payment)."""
        pods = dict(PODS, **{"product-b": PODS["product-b"][:2] + ([1, 4], {1: 100, 4: None}) + PODS["product-b"][4:]})
        b = RunBuilder(self.tmp.name, pods=pods).build()
        b = judge.Run(b, 170).groups()[0][PRODUCT]["pods"]["product-b"]
        self.assertEqual(b["thread_count"], 1)
        self.assertIsNotNone(b["cycle"])
        self.assertEqual(b["thread_cycle"], b["cycle"])

    def test_r2_capacity_equal_to_rps_is_not_bound(self):
        run = self.run_of()
        capacity = run.groups()[0][PRODUCT]["capacity"]
        self.assertAlmostEqual(capacity, 1000 / 8 + 1000 / 12 + 1000 / 13)
        run.rps = capacity
        self.assertEqual(run.groups()[0][PRODUCT]["r2"], "리스너 밖이 상한")
        run.rps = math.nextafter(capacity, math.inf)
        self.assertEqual(run.groups()[0][PRODUCT]["r2"], "리스너 시간이 상한")

    def test_r4_decomposition_signs_and_values(self):
        groups, _ = self.run_of().groups()
        c = groups[PRODUCT]["pods"]["product-c"]
        self.assertAlmostEqual(c["cycle"], 5 / 90 * 1000)
        self.assertAlmostEqual(c["m"], 13.0)
        self.assertAlmostEqual(c["server"], 3.5)          # after - before. 부호를 바꾸면 음수가 된다
        self.assertAlmostEqual(c["commit"], 1.5)
        self.assertAlmostEqual(c["lock"], 0.5)
        self.assertAlmostEqual(c["stmts"], 11.0)
        self.assertAlmostEqual(c["rtt"], 0.25)            # load 표본의 중앙값. before 표본(9999)은 쓰지 않는다
        self.assertAlmostEqual(c["net"], 2.75)
        self.assertEqual(c["stall"], 0.0)
        self.assertAlmostEqual(c["throttle"], 0.2)
        self.assertIsNone(c["psi"])
        self.assertIsNone(groups[PRODUCT]["pods"]["product-a"]["cycle"])   # 밀린 적이 없으면 주기를 내지 않는다
        parts = judge.excess(PRODUCT, c)
        self.assertAlmostEqual(sum(parts[name] for name, _ in judge.COMPONENTS), parts["total"])
        self.assertTrue(judge.causes(parts).startswith("주 원인 리스너 밖(오프셋 커밋 · 재시도 대기)"))

    def test_r4_main_cause_threshold(self):
        parts = {"out": 5, "commit": 3, "lock": 0, "server": 1, "net": 0, "rest": 1, "total": 10}
        self.assertTrue(judge.causes(parts).startswith("주 원인 리스너 밖(오프셋 커밋 · 재시도 대기); 부 원인 커밋(fsync)"))
        parts["out"], parts["server"] = 4.99, 1.01
        self.assertIn("주 원인 없음(복합); 부 원인 리스너 밖(오프셋 커밋 · 재시도 대기), 커밋(fsync)", judge.causes(parts))
        self.assertEqual(judge.causes({**parts, "total": 0}), "초과 없음")

    def test_r3_covariates(self):
        groups, _ = self.run_of().groups()
        r3 = groups[PRODUCT]["r3"]
        self.assertEqual(r3["verdict"], "차이 있음")
        self.assertEqual(r3["slow"], {"product-b", "product-c"})               # 12 = 8 × 1.5 는 느린 쪽
        self.assertEqual((r3["node"], r3["throttle"], r3["psi"], r3["failures"], r3["server"]),
                         ("같이 움직임", "같이 움직임", "모름", "아님", "아님"))

    def test_r3_no_difference(self):
        pods = {name: (v[0], v[1], v[2], v[3], 10.0, *v[5:]) for name, v in PODS.items()}
        self.assertEqual(self.run_of(pods=pods).groups()[0][PRODUCT]["r3"]["verdict"], "차이 없음")

    def test_missing_ip_keeps_r1_and_drops_pod_values(self):
        groups, parts = self.run_of(with_ip=False).groups()
        self.assertEqual(parts[(PRODUCT, "order.created", 1)]["verdict"], "밀림")
        c = groups[PRODUCT]["pods"]["product-c"]
        self.assertIsNone(c["cycle"])
        self.assertNotIn("server", c)
        self.assertEqual(groups[PRODUCT]["r3"]["server"], "모름")
        self.assertIsNone(judge.excess(PRODUCT, c))

    def test_rebalance_makes_r2_r3_undecided(self):
        groups, _ = self.run_of(hosts={(1, 130): "10.0.0.3"}).groups()
        self.assertEqual(groups[PRODUCT]["r2"], "미판정(재할당)")
        self.assertIsNone(groups[PRODUCT]["r3"])
        self.assertEqual(groups[PAYMENT]["r2"], "리스너 시간이 상한")

    def append_ps(self, prefix, stage, event, count, timer_ps):
        path = Path(f"{prefix}-ps.tsv")
        ips = sorted({line.split("\t")[4] for line in path.read_text().splitlines()
                      if "\tpeekcart_product\t" in line})
        with path.open("a") as handle:
            for ip in ips:
                handle.write(f"{stage}\t0\tstmt\tpeekcart_product\t{ip}\t{event}\t{count}\t{timer_ps}\t0\n")

    def test_statement_first_seen_in_run_starts_from_zero(self):
        # 2026-12-15 세션 w1: 수집이 COUNT_STAR > 0 행만 남겨 run 중에 처음 생긴 rollback 은 before 행이 없다.
        base = self.run_of(name="base").groups()[0][PRODUCT]["pods"]["product-c"]
        prefix = RunBuilder(self.tmp.name, name="first").build()
        self.append_ps(prefix, "after", "statement/sql/rollback", 900, 9 * 10**12)
        c = judge.Run(prefix, 170).groups()[0][PRODUCT]["pods"]["product-c"]
        self.assertGreater(c["stmts"], base["stmts"])
        self.assertGreater(c["server"], base["server"])
        self.assertAlmostEqual(c["commit"], base["commit"])

    def test_row_missing_after_stays_unknown(self):
        prefix = RunBuilder(self.tmp.name, name="gone").build()
        self.append_ps(prefix, "before", "statement/sql/rollback", 900, 9 * 10**12)
        c = judge.Run(prefix, 170).groups()[0][PRODUCT]["pods"]["product-c"]
        self.assertNotIn("server", c)

    def test_unknown_db_or_rtt_is_not_zero(self):
        c = self.run_of(ps_unknown=True).groups()[0][PRODUCT]["pods"]["product-c"]
        self.assertNotIn("server", c)
        self.assertIsNone(judge.excess(PRODUCT, c))

    def test_invalid_conditions(self):
        self.assertEqual(self.run_of().invalid(), [])
        self.assertEqual(self.run_of(k6_exit=99).invalid(), ["k6 부하 판정 무효"])
        self.assertEqual(self.run_of(restarted="product-b").invalid(), ["Pod 교체 · 재시작(또는 Pod 기록 없음)"])
        # 유입 구간 안의 표본이 15초 비면 무효, 15초(두 표본 빠짐)까지는 유효다.
        self.assertEqual(self.run_of(drop_epochs=(125, 130)).invalid(), [])
        self.assertEqual(self.run_of(drop_epochs=(125, 130, 135)).invalid(), ["lag 표본 간격 20초"])

    def test_summary_excludes_invalid_runs(self):
        RunBuilder(self.tmp.name, name="s1").build()
        RunBuilder(self.tmp.name, name="s2").build(k6_exit=99)
        result = subprocess.run([sys.executable, "-B", str(SCRIPTS / "d128-judge.py"),
                                 str(Path(self.tmp.name) / "s1"), str(Path(self.tmp.name) / "s2")],
                                text=True, capture_output=True, check=True)
        self.assertIn("## s2 (spread) 무효: k6 부하 판정 무효", result.stdout)
        self.assertIn("제외\ts2\tk6 부하 판정 무효", result.stdout)
        self.assertIn(f"요약\tspread\t{PRODUCT}\tR1 밀림 1/1", result.stdout)

    def test_no_inflow_window(self):
        run = self.run_of()
        run.lag = {e: {k: (v[0], 1000, v[2], v[3]) for k, v in sample.items()} for e, sample in run.lag.items()}
        run.window = run.load_window()
        self.assertIsNone(run.window)
        out = io.StringIO()
        judge.report(run, out)
        self.assertIn("유입 구간 없음", out.getvalue())

    def test_node_cpu_sums_load_window_per_node(self):
        # ADR-0054: 노드 크기 결정은 노드 단위로 본다. 부하 구간 두 시점만 쓰고, 한 Pod 라도 모르면 그 노드는 '?' 다.
        prefix = RunBuilder(self.tmp.name).build()
        rows = [
            "load_start\t100\tmysql\tmysql-1\tuid-m\tdb-node\t1000000\t0\t0\t0\t0",
            "load_end\t110\tmysql\tmysql-1\tuid-m\tdb-node\t30000000\t0\t0\t0\t0",
            "load_start\t100\torder-service\torder-1\tuid-o1\tsync-node\t0\t0\t0\t0\t0",
            "load_end\t110\torder-service\torder-1\tuid-o1\tsync-node\t9000000\t0\t0\t0\t0",
            "load_start\t100\tgateway\tgateway-1\tuid-g\tsync-node\t0\t0\t0\t0\t0",
            "load_end\t110\tgateway\tgateway-1\tuid-g\tsync-node\t6000000\t0\t0\t0\t0",
            "load_start\t100\tkafka\tkafka-1\tuid-k\tdata-node\t0\t0\t0\t0\t0",
            "load_end\t110\tkafka\tkafka-1\tuid-k2\tdata-node\t4000000\t0\t0\t0\t0",
        ]
        with open(prefix.parent / f"{prefix.name}-cpu.tsv", "a") as f:
            f.write("\n".join(rows) + "\n")
        run = judge.Run(prefix, 170)
        self.assertAlmostEqual(run.node_cpu["db-node"][0], 2.9)
        self.assertEqual(run.node_cpu["sync-node"][1], 2)
        self.assertAlmostEqual(run.node_cpu["sync-node"][0], 1.5)
        self.assertIsNone(run.node_cpu["data-node"][0])  # 재시작으로 UID 가 바뀌었다
        self.assertNotIn("n1", run.node_cpu)              # before/after 만 있는 Pod 는 넣지 않는다
        out = io.StringIO()
        judge.report(run, out)
        self.assertIn("노드\tdb-node\t부하 구간 2.90코어\tPod 1개", out.getvalue())
        self.assertIn("노드\tdata-node\t부하 구간 ?코어\tPod 1개", out.getvalue())

    def test_commit_signal_is_per_commit(self):
        """확인 신호는 커밋 1회 기준이다(D-128 §5.1 결정 3). 레코드당 커밋이 1.3회면 레코드당 커밋 시간과 견줄 때 신호가 1.3배
        작아진다. P4 spread 가 이 차이로 모순이 됐다(sync 합 3.82ms 는 레코드당 8.95ms 의 43%, 커밋 1회 7.3ms 의 52%)."""
        prefix = RunBuilder(self.tmp.name).build()
        ps = prefix.parent / f"{prefix.name}-ps.tsv"
        text = ps.read_text()
        text = re.sub(r"^(after\t0\tstmt\t\S+\t\S+\tstatement/sql/commit\t)3360\t", r"\g<1>4368\t", text, flags=re.M)
        text = re.sub(r"^(after\t0\tfile\t-\t-\twait/io/file/sql/binlog\t1000\t)\d+", r"\g<1>300000000000", text, flags=re.M)
        text = re.sub(r"^(after\t0\tfile\t-\t-\twait/io/file/innodb/innodb_log_file\t1000\t)\d+", r"\g<1>350000000000",
                      text, flags=re.M)
        ps.write_text(text)
        run = judge.Run(prefix, 170)
        pod = run.groups()[0][PRODUCT]["pods"]["product-c"]
        self.assertAlmostEqual(pod["commit"], 1.5)                    # 레코드당
        self.assertAlmostEqual(pod["commit_once"], 1.5 / 1.3)         # 커밋 1회
        total, share, verdict = judge.commit_signal(run.syncs(), pod["commit_once"])
        self.assertAlmostEqual(total, 0.65)
        self.assertEqual(verdict, "fsync 확인")                        # 0.65 ÷ 1.154 = 56%
        self.assertEqual(judge.commit_signal(run.syncs(), pod["commit"])[2], "신호 없음")   # 레코드당이면 43%
        out = io.StringIO()
        judge.report(run, out)
        self.assertIn(f"커밋 확인\t{PRODUCT}\tproduct-c\tsync 합 0.650ms ÷ 커밋 1회 1.154ms = 56%\tfsync 확인", out.getvalue())

    def test_commit_signal_boundary_and_unknown(self):
        syncs = {"innodb_log_file": (10, 1.0), "binlog": (10, 1.0)}
        self.assertEqual(judge.commit_signal(syncs, 4.0)[2], "fsync 확인")             # 정확히 50%
        self.assertEqual(judge.commit_signal(syncs, math.nextafter(4.0, math.inf))[2], "신호 없음")
        self.assertEqual(judge.commit_signal({"binlog": (10, 1.0)}, 4.0)[2], "?")      # redo 가 없으면 모름
        self.assertEqual(judge.commit_signal(syncs, None)[2], "?")

    def test_mode_summary_retry_share(self):
        slow = dict(PODS, **{"product-c": PODS["product-c"][:3] + (50,) + PODS["product-c"][4:]})  # contend: 100ms
        RunBuilder(self.tmp.name, name="c1", pods=slow).build()
        RunBuilder(self.tmp.name, name="s1").build()
        result = subprocess.run([sys.executable, "-B", str(SCRIPTS / "d128-judge.py"),
                                 str(Path(self.tmp.name) / "c1"), str(Path(self.tmp.name) / "s1")],
                                text=True, capture_output=True, check=True)
        out = result.stdout
        self.assertIn("## c1 (contend)", out)
        self.assertIn(f"요약\tcontend\t{PRODUCT}\tR1 밀림 1/1\tR2 리스너 밖이 상한 1", out)
        self.assertIn(f"요약\tspread\t{PAYMENT}\tR1 밀림 1/1\tR2 리스너 시간이 상한 1", out)
        contend, spread, local = 100.0, 5 / 90 * 1000, 1000 / 85.6
        self.assertIn(f"경합 몫\t{PRODUCT}\t스레드 주기 contend {contend:.2f} - spread {spread:.2f} = {contend - spread:.2f}ms, "
                      f"contend 초과의 {(contend - spread) / (contend - local):.0%}", out)
        self.assertIn("자원\tmysql\tmysql-1\t스로틀 0.100", out)
        self.assertIn("파일 sync\tbinlog 1000회 평균 2.000ms", out)
        self.assertIn("R3\t" + PRODUCT + "\t차이 있음", out)


if __name__ == "__main__":
    unittest.main()
