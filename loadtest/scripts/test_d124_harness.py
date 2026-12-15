#!/usr/bin/env python3
"""D-124 하네스 스텁 검사 (docs/plans/D-124.md §8 P2 · P3 · P4).

PATH 앞에 kubectl · gcloud 스텁을 두고 실제 셸 스크립트를 돌린다. 클러스터와 loadgen 은 부르지 않는다.
d078-s3-run.sh 의 Grafana annotate(python3 d078-capture.py)도 스텁이 가로챈다.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent.parent

STUB = textwrap.dedent(r'''
    import os, shutil, sys, time
    from pathlib import Path

    state = Path(os.environ["STUB_STATE"])
    name, args = STUB_NAME, sys.argv[1:]
    joined = " ".join(args)

    def log(entry):
        with open(state / "calls.log", "a") as handle:
            handle.write(entry + "\n")

    def read(file, default=""):
        path = state / file
        return path.read_text() if path.exists() else default

    if name == "python3":
        if any(arg.endswith("d078-capture.py") for arg in args):
            log("annotate")
            sys.exit(0)
        os.execv(sys.executable, [sys.executable, *args])

    if name == "sleep":
        sys.exit(0)

    if name == "gcloud":
        if "scp" in args:
            positional = [a for a in args[args.index("scp") + 1:] if not a.startswith("-") and a != "asia-northeast3-a"]
            Path(positional[1]).write_text(read("k6.json", "{}"))
            sys.exit(0)
        command = args[args.index("--command") + 1]
        if "k6 run" not in command:
            log("warmup")
            sys.exit(0)
        log("k6")
        time.sleep(float(os.environ.get("STUB_K6_SECONDS", "0")))
        for file in ("prom.txt", "select.txt", "order-prom.txt"):
            after = state / (file + ".after")
            if after.exists():
                shutil.copy(after, state / file)
        sys.exit(int(os.environ.get("STUB_K6_RC", "0")))

    # kubectl
    if "scale" in args:
        log("scale " + next(a for a in args if a.startswith("--replicas")))
        sys.exit(0)
    if "rollout" in args:
        sys.exit(1 if "deploy/redis" in args and os.environ.get("STUB_REDIS_ROLLOUT_FAIL") else 0)
    if args[2] == "wait":
        sys.exit(0)
    if "exec" in args:
        target = args[args.index("exec") + 1:]
        target = [a for a in target if a != "-i"]
        if "redis-cli" in args:
            print("OK" if "FLUSHALL" in args else "101")
        elif "curl" in args:
            print(read("order-prom.txt" if target[0].startswith("order") else "prom.txt"), end="")
        elif "cpu.stat" in joined:
            print("usage_usec 1000\nthrottled_usec 10")
        elif "df" in args:
            print(f"Filesystem 1048576-blocks Used Available Capacity Mounted\n/dev/x 10000 100 9000 2% {args[-1]}")
        elif "kafka-consumer-groups.sh" in joined:
            print("GROUP TOPIC PARTITION CURRENT-OFFSET LOG-END-OFFSET LAG\ng1 order.created 0 5 5 0")
        elif "mysql" in args:
            sql = args[-1] if "-e" in args else sys.stdin.read()
            if "performance_schema" in sql and "peekcart_product" in sql:
                print(read("select.txt"), end="")
            elif "performance_schema" in sql:
                print(read("ps.txt"), end="")
            elif "exception_type" in sql:
                print("OptimisticLockException\t3")
            elif "FROM orders" in sql and "GROUP BY" not in sql:
                print(read("orders.txt", "0"), end="")
            else:
                print("0")
        sys.exit(0)
    if args[2] == "get":
        if "custom-columns" in joined:
            print("NAME UID RESTARTS LAST_REASON\norder-1 uid-order-1 0 <none>")
        elif "deploy" in args:
            print("true", end="")
        elif "endpoints" in args:
            print(os.environ.get("STUB_REDIS_EPS", ""), end="")
        elif "app=redis" in args:
            print(os.environ.get("STUB_REDIS_LEFT", ""), end="")
        elif "svc" in args:
            print("10.0.0.5", end="")
        elif "app=product-service" in args and "--no-headers" in args:
            print("product-1 1/1 Running 0 1m")
        elif "app=product-service" in args:
            print("product-1", end="")
        elif "app=order-service" in args:
            print("order-1", end="")
        elif "app=mysql" in args:
            print("mysql-1", end="")
        else:
            path = joined
            values = {"uid": "uid-" + args[4], "startTime": "2026-12-08T00:00:00Z", "imageID": "img@sha256:x",
                      "limits.cpu": "2", "PEEKCART_CACHE_ENABLED": "true", "DBMAXCONCURRENCY": "1"}
            print(next((v for k, v in values.items() if k in path), ""), end="")
        sys.exit(0)
    sys.exit(0)
''')

PROM_BEFORE = """# HELP cache_gets_total
cache_gets_total{cache="product",name="product",result="hit"} 100.0
cache_gets_total{cache="product",name="product",result="miss"} 10.0
cache_load_coalesced_total{cache="product"} 5.0
cache_load_coalesced_total{cache="productStock"} 2.0
cache_stale_served_total{cache="product"} 0.0
cache_refresh_rejected_total{cache="productStock"} 1.0
"""
PROM_AFTER = """cache_gets_total{cache="product",name="product",result="hit"} 900.0
cache_gets_total{cache="product",name="product",result="miss"} 30.0
cache_load_coalesced_total{cache="product"} 15.0
cache_load_coalesced_total{cache="productStock"} 4.0
cache_stale_served_total{cache="product"} 0.0
cache_refresh_rejected_total{cache="productStock"} 4.0
"""


class Harness:
    def __init__(self, extra_stubs=("sleep",)):
        self.directory = tempfile.TemporaryDirectory(prefix="d124-harness-")
        self.path = Path(self.directory.name)
        self.state = self.path / "state"
        self.bin = self.path / "bin"
        self.out = self.path / "out"
        for d in (self.state, self.bin, self.out):
            d.mkdir()
        stub = self.bin / "stub.py"
        stub.write_text(f"#!{sys.executable}\n" + STUB)
        for name in ("kubectl", "gcloud", "python3", *extra_stubs):
            target = self.bin / name
            target.write_text(f"#!{sys.executable}\nimport runpy\n"
                              f"runpy.run_path({str(stub)!r}, init_globals={{'STUB_NAME': {name!r}}}, run_name='__main__')\n")
            target.chmod(0o755)

    def put(self, name, text):
        (self.state / name).write_text(text)

    def calls(self):
        log = self.state / "calls.log"
        return log.read_text().split() if log.exists() else []

    def run(self, script, **env):
        environment = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", STUB_STATE=str(self.state), **env)
        with open(self.path / "stdout.txt", "w") as stdout:
            # 백그라운드 sleep 이 파이프를 잡고 있어도 기다리지 않게 파일로 받는다.
            result = subprocess.run(["bash", str(SCRIPTS / script)], cwd=ROOT, env=environment,
                                    stdout=stdout, stderr=subprocess.STDOUT, timeout=120)
        return result.returncode, (self.path / "stdout.txt").read_text()

    def close(self):
        self.directory.cleanup()


def meta(path):
    return dict(line.rstrip("\n").split("\t", 1) for line in path.read_text().splitlines() if "\t" in line)


class CellTest(unittest.TestCase):
    """P2 · P3: d026-run-cell.sh."""

    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        self.h.put("prom.txt", PROM_BEFORE)
        self.h.put("prom.txt.after", PROM_AFTER)
        self.h.put("select.txt", "1000\n")
        self.h.put("select.txt.after", "1450\n")
        self.h.put("k6.json", json.dumps({"metrics": {
            "http_reqs": {"rate": 2600.0}, "http_req_duration": {"p(95)": 180, "avg": 90},
            "http_req_failed": {"value": 0.05}, "status_503": {"passes": 5, "fails": 95, "value": 0.05}}}))

    def cell(self, **env):
        base = {"EP": "detail", "CACHE": "on", "MYSQL": "L1", "REP": "2", "OUTDIR": str(self.h.out)}
        return self.h.run("d026-run-cell.sh", **{**base, **env})

    def collect(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "d026-collect.py"), str(self.h.out)],
                                text=True, capture_output=True, check=True)
        section = result.stdout.split("=== run 별 503", 1)[1].split("\n\n", 1)[0].splitlines()
        header = section[1].split("\t")
        return [dict(zip(header, line.split("\t"))) for line in section[2:]]

    def test_d109_metrics_and_selects_are_captured(self):
        rc, output = self.cell()
        self.assertEqual(rc, 0, output)
        m = meta(self.h.out / "mysqlL1-detail-cacheon-r2.meta")
        self.assertEqual((m["cache_load_coalesced_total_before"], m["cache_load_coalesced_total_after"]), ("7", "19"))
        self.assertEqual((m["cache_refresh_rejected_total_before"], m["cache_refresh_rejected_total_after"]),
                         ("1", "4"))
        self.assertEqual((m["product_select_before"], m["product_select_after"]), ("1000", "1450"))
        self.assertEqual(m["outage"], "0")
        [row] = self.collect()
        self.assertEqual((row["status_503_pct"], row["cache_load_coalesced_total"], row["cache_stale_served_total"],
                          row["cache_refresh_rejected_total"], row["product_select"]),
                         ("5.000", "12", "0", "3", "450"))

    def test_registered_on_first_increment_means_absent_is_zero(self):
        # 스크레이프는 성공했는데(cache_gets_total 이 있다) 지표 줄이 없으면 아직 한 번도 오르지 않은 것이다.
        self.h.put("prom.txt", PROM_BEFORE.replace('cache_refresh_rejected_total{cache="productStock"} 1.0\n', ""))
        self.cell()
        m = meta(self.h.out / "mysqlL1-detail-cacheon-r2.meta")
        self.assertEqual(m["cache_refresh_rejected_total_before"], "0")
        self.assertEqual(self.collect()[0]["cache_refresh_rejected_total"], "4")

    def test_unreadable_values_are_question_mark_and_excluded(self):
        self.h.put("prom.txt", PROM_BEFORE.replace("} 5.0", "} NaN"))   # 형식 오류
        self.h.put("select.txt", "")                                      # performance_schema 를 읽지 못함
        self.h.put("k6.json", json.dumps({"metrics": {
            "http_reqs": {"rate": 2600.0}, "http_req_duration": {"p(95)": 180, "avg": 90},
            "http_req_failed": {"value": 0}}}))                           # status_503 없음
        self.cell()
        m = meta(self.h.out / "mysqlL1-detail-cacheon-r2.meta")
        self.assertEqual(m["cache_load_coalesced_total_before"], "?")
        self.assertEqual(m["product_select_before"], "?")
        [row] = self.collect()
        self.assertEqual((row["status_503_pct"], row["cache_load_coalesced_total"], row["product_select"]),
                         ("-", "제외", "제외"))
        self.assertEqual(row["cache_refresh_rejected_total"], "3")      # 다른 지표는 그대로 쓴다

    def test_counter_reversal_is_excluded(self):
        self.h.put("select.txt.after", "900\n")     # MySQL 재시작으로 누계가 되돌아간 경우
        self.cell()
        self.assertEqual(self.collect()[0]["product_select"], "제외")

    def test_scrape_failure_is_question_mark_not_zero(self):
        self.h.put("prom.txt.after", "")
        self.cell()
        m = meta(self.h.out / "mysqlL1-detail-cacheon-r2.meta")
        self.assertEqual({m[f"{k}_after"] for k in ("cache_load_coalesced_total", "cache_stale_served_total",
                                                    "cache_refresh_rejected_total")}, {"?"})

    def test_outage_order_and_restore_after_k6_failure(self):
        rc, output = self.cell(OUTAGE="1", STUB_K6_RC="1")
        self.assertEqual(rc, 0, output)
        calls = self.h.calls()
        self.assertEqual([c for c in calls if c in ("warmup", "k6", "scale")],
                         ["warmup", "scale", "k6", "scale"])
        self.assertEqual([c for c in calls if c.startswith("--replicas")], ["--replicas=0", "--replicas=1"])
        self.assertLess(calls.index("--replicas=0"), calls.index("k6"))
        m = meta(self.h.out / "mysqlL1-detail-cacheon-r2-outage.meta")
        self.assertEqual((m["outage"], m["redis_restored"]), ("1", "ok"))
        self.assertLessEqual(int(m["outage_start"]), int(m["outage_end"]))
        [row] = self.collect()
        self.assertEqual(row["block"], "L1-outage")

    def test_outage_not_down_aborts_and_still_restores(self):
        rc, output = self.cell(OUTAGE="1", STUB_REDIS_EPS="10.1.2.3")
        self.assertEqual(rc, 1, output)
        calls = self.h.calls()
        self.assertNotIn("k6", calls)
        self.assertEqual([c for c in calls if c.startswith("--replicas")], ["--replicas=0", "--replicas=1"])
        self.assertIn("Redis 가 내려가지 않았다", output)

    def test_outage_restore_failure_exits_6(self):
        rc, output = self.cell(OUTAGE="1", STUB_REDIS_ROLLOUT_FAIL="1")
        self.assertEqual(rc, 6, output)
        m = meta(self.h.out / "mysqlL1-detail-cacheon-r2-outage.meta")
        self.assertEqual(m["redis_restored"], "fail")

    def test_no_outage_never_scales(self):
        self.cell(STUB_K6_RC="1")
        self.assertFalse([c for c in self.h.calls() if c.startswith("--replicas")])


ORDER_PROM = """hikaricp_connections_usage_seconds_count{pool="HikariPool-1"} 1000.0
hikaricp_connections_usage_seconds_sum{pool="HikariPool-1"} 5.0
outbox_publish_seconds_count{result="success"} 100.0
outbox_publish_seconds_count{result="failure"} 7.0
"""


class S3RunTest(unittest.TestCase):
    """P4: d078-s3-run.sh J4=1."""

    def setUp(self):
        self.h = Harness(extra_stubs=())
        self.addCleanup(self.h.close)
        self.h.put("order-prom.txt", ORDER_PROM)
        self.h.put("orders.txt", "0\n")
        self.h.put("ps.txt", "50000\t123456789000\n")

    def s3(self, **env):
        base = {"SESSION_DIR": str(self.h.out), "CONFIG": "c0", "RUN": "c1", "MODE": "contend", "GW_IP": "10.0.0.9",
                "J4": "1"}
        return self.h.run("d078-s3-run.sh", **{**base, **env})

    def j4_rows(self):
        lines = (self.h.out / "s3/c0/c1-j4.tsv").read_text().splitlines()
        header = lines[0].split("\t")
        return [dict(zip(header, line.split("\t"))) for line in lines[1:]]

    def test_listener_and_partition_lag_files_are_written(self):
        rc, output = self.s3()
        self.assertEqual(rc, 0, output)
        listener = (self.h.out / "s3/c0/c1-listener.tsv").read_text().splitlines()
        self.assertEqual(listener[0], "service\tpod\tlistener\tresult\trecords\tseconds\tmean_ms")
        lag = (self.h.out / "s3/c0/c1-lag-partitions.tsv").read_text().splitlines()
        self.assertEqual(lag[0], "epoch\tgroup\ttopic\tpartition\tcurrent\tlog_end\tlag")
        cpu = [line.split("\t") for line in (self.h.out / "s3/c0/c1-cpu.tsv").read_text().splitlines()]
        self.assertEqual(cpu[0][6:], ["usage_usec", "throttled_usec", "nr_periods", "nr_throttled"])
        product = [row for row in cpu[1:] if row[2] == "product-service"]
        self.assertEqual([row[0] for row in product], ["before", "after"])
        # 대역은 노드를 주지 않고 cpu.stat 에 두 키만 있다. 없는 값은 0 이 아니라 '?' 다.
        self.assertEqual(product[0][3:], ["product-1", "uid-product-1", "?", "1000", "10", "?", "?"])

    def test_dry_run_prints_four_points(self):
        rc, output = self.s3(DRY_RUN="1")
        self.assertEqual(rc, 0)
        self.assertIn("load_start(t0+125s) load_end(t1) alone_start(t1+5s) full(t_full)", output)

    def test_four_snapshots_in_order(self):
        started = time.time()
        rc, output = self.s3(J4_DELAY="1", STUB_K6_SECONDS="3")
        self.assertEqual(rc, 0, output)
        rows = self.j4_rows()
        self.assertEqual([r["stage"] for r in rows], ["load_start", "load_end", "alone_start", "full"])
        epochs = [int(r["epoch"]) for r in rows]
        self.assertEqual(epochs, sorted(epochs))
        self.assertGreaterEqual(epochs[2] - epochs[1], 4)  # t1 + 5초 (초 단위 반올림)
        first = rows[0]
        self.assertEqual((first["mode"], first["pod"], first["uid"], first["hikari_usage_count"],
                          first["hikari_usage_sum_s"], first["publish_success"], first["ps_timer_ps"]),
                         ("contend", "order-1", "uid-order-1", "1000.0", "5.0", "100.0", "123456789000"))
        counts = (self.h.out / "s3/c0/c1-counts.txt").read_text()
        self.assertIn("## dlq order by exception_type\nOptimisticLockException\t3", counts)
        pods = (self.h.out / "s3/c0/c1-pods.txt").read_text()
        self.assertEqual(pods.count("## "), 2)
        self.assertIn("order-1 uid-order-1 0 <none>", pods)
        self.assertLess(time.time() - started, 60)

    def test_unreadable_performance_schema_is_question_mark(self):
        self.h.put("ps.txt", "")
        self.h.put("order-prom.txt", ORDER_PROM.replace('outbox_publish_seconds_count{result="success"} 100.0\n', ""))
        self.s3(J4_DELAY="1", STUB_K6_SECONDS="2")
        rows = self.j4_rows()
        self.assertEqual(len(rows), 4)
        self.assertEqual({(r["ps_statements"], r["ps_timer_ps"], r["publish_success"]) for r in rows},
                         {("?", "?", "?")})
        result = subprocess.run([sys.executable, str(SCRIPTS / "d124-j4.py"), str(self.h.out / "s3/c0")],
                                text=True, capture_output=True, check=True)
        self.assertIn("미판정(performance_schema 에서 peekcart_order 행을 읽지 못함", result.stdout)

    def test_k6_ending_inside_setup_skips_load_start(self):
        rc, output = self.s3(J4_DELAY="30", STUB_K6_SECONDS="0")
        self.assertEqual(rc, 0, output)
        self.assertEqual([r["stage"] for r in self.j4_rows()], ["load_end", "alone_start", "full"])

    def test_without_j4_no_j4_file(self):
        rc, output = self.s3(J4="0")
        self.assertEqual(rc, 0, output)
        self.assertFalse((self.h.out / "s3/c0/c1-j4.tsv").exists())
        self.assertIn("## dlq product by exception_type", (self.h.out / "s3/c0/c1-counts.txt").read_text())


if __name__ == "__main__":
    unittest.main()
