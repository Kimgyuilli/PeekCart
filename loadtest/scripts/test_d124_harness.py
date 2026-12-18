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
            if "export" in args:
                item = args[args.index("--item") + 1]
                log("export:" + item)
                sys.exit(1 if item == os.environ.get("STUB_EXPORT_FAIL") else 0)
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
        (state / "k6.done").write_text("")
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
    if args[2] == "apply" and "kafka-lag-probe.yml" in joined:
        log("lag-probe-apply")
        sys.exit(0)
    if args[2] == "wait":
        if "pod/kafka-lag-probe" in args:
            log("lag-probe-wait")
            sys.exit(1 if os.environ.get("STUB_LAG_PROBE_FAIL") else 0)
        sys.exit(0)
    if "exec" in args:
        target = args[args.index("exec") + 1:]
        target = [a for a in target if a != "-i"]
        if "redis-cli" in args:
            print("OK" if "FLUSHALL" in args else "101")
        elif "/dev/tcp" in joined:
            if os.environ.get("STUB_RTT_FAIL"):
                sys.exit(1)
            log("rtt " + target[0])
            print("\n".join(f"{t} 250" for t in args[args.index("_") + 1:]))
        elif "curl" in args:
            print(read("order-prom.txt" if target[0].startswith("order") else "prom.txt"), end="")
        elif "cpu.stat" in joined:
            print("usage_usec 1000\nthrottled_usec 10")
            if "cpu.pressure" in joined and target[0].startswith("product"):
                print("some avg10=0.00 avg60=0.00 avg300=0.00 total=777\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=5")
        elif "df" in args:
            print(f"Filesystem 1048576-blocks Used Available Capacity Mounted\n/dev/x 10000 100 9000 2% {args[-1]}")
        elif "kafka-consumer-groups.sh" in joined:
            (state / "lag-target").write_text(target[0] + " " + args[args.index("--bootstrap-server") + 1])
            time.sleep(float(os.environ.get("STUB_LAG_SECONDS", "0")))
            # k6 뒤 STUB_DRAIN_LAG_CALLS 번은 g1 에 lag 3 을 남겨 배수가 이어지게 한다.
            lagging = 0
            if (state / "k6.done").exists():
                calls = int(read("drain-calls", "0")) + 1
                (state / "drain-calls").write_text(str(calls))
                lagging = 3 if calls <= int(os.environ.get("STUB_DRAIN_LAG_CALLS", "0")) else 0
            print("GROUP TOPIC PARTITION CURRENT-OFFSET LOG-END-OFFSET LAG CONSUMER-ID HOST CLIENT-ID\n"
                  f"g1 order.created 0 5 {5 + lagging} {lagging} consumer-g1-1-abc /10.4.0.7 consumer-g1-1\n"
                  "g2 order.created 1 - 0 - - - -")
        elif "mysql" in args:
            sql = args[-1] if "-e" in args else sys.stdin.read()
            # 초기화 · 검증 · 재고 소진 SQL 은 파일 앞에 붙은 사용자 변수를 남긴다(D-131). 없으면 '-'.
            tags = (("UPDATE inventories SET stock = @stock", "reset-product"), ("DELETE FROM order_items", "reset-order"),
                    ("negative_stock_rows", "verify"), ("'inv_summary'", "stockout-product"), ("SELECT 'ord'", "stockout-order"))
            tag = next((t for key, t in tags if key in sql), None)
            if tag:
                pre = [l.replace(" ", "") for l in sql.splitlines() if l.startswith("SET @") and "COALESCE" not in l]
                log(f"sql:{tag}:{pre[0] if pre else '-'}")
            if tag == "reset-product":
                stock = os.environ.get("STUB_START_STOCK") or (pre[0].split("=")[1].rstrip(";") if pre else "100000")
                print(f"1000\t{stock}\t0")
            elif tag in ("stockout-product", "stockout-order"):
                print(read(tag + ".txt", "0"), end="")
            elif "by_account_by_event_name" in sql:
                print(read("ps-account.txt"), end="")
            elif "performance_schema" in sql and "peekcart_product" in sql:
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
        if "nodeSelector" in joined:
            # 역할 배치 검사(D-128 §4.3). 기본은 모두 맞다.
            print(read("placement-pods.txt", "pod\torder-1\tsync\tn-sync\npod\tproduct-1\tconsumer\tn-consumer\n"), end="")
        elif "peekcart\\.io/role" in joined and "node" in args:
            print("node\tn-sync\tsync\nnode\tn-consumer\tconsumer\nnode\tn-mon\tmonitoring\n", end="")
        elif "custom-columns" in joined:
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
        elif "app=kafka" in args:
            print("kafka-1", end="")
        elif "app=gateway" in args:
            print("gateway-1 gateway-2", end="")
        elif "app=user-service" in args:
            print("user-1", end="")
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
        lag = [line.split("\t") for line in (self.h.out / "s3/c0/c1-lag-partitions.tsv").read_text().splitlines()]
        self.assertEqual(lag[0], ["epoch", "group", "topic", "partition", "current", "log_end", "lag", "host"])
        # 할당된 파티션은 consumer IP(앞의 '/' 를 뗀다), 할당이 없거나 커밋 전이면 '-' 다(D-128 P4 파티션 → Pod).
        self.assertEqual(next(r for r in lag[1:] if r[1] == "g1")[1:], ["g1", "order.created", "0", "5", "5", "0", "10.4.0.7"])
        self.assertEqual(next(r for r in lag[1:] if r[1] == "g2")[1:], ["g2", "order.created", "1", "-", "0", "0", "-"])
        cpu = [line.split("\t") for line in (self.h.out / "s3/c0/c1-cpu.tsv").read_text().splitlines()]
        self.assertEqual(cpu[0][6:], ["usage_usec", "throttled_usec", "nr_periods", "nr_throttled", "psi_some_usec"])
        product = [row for row in cpu[1:] if row[2] == "product-service"]
        self.assertEqual([row[0] for row in product], ["before", "after"])
        # 대역은 노드를 주지 않고 cpu.stat 에 두 키만 있다. 없는 값은 0 이 아니라 '?' 다. PSI 는 some 의 total 이다.
        self.assertEqual(product[0][3:], ["product-1", "uid-product-1", "?", "1000", "10", "?", "?", "777"])
        # MySQL · 브로커도 남긴다. cpu.pressure 가 없으면 PSI 만 '?' 다.
        self.assertEqual([(row[0], row[3], row[10]) for row in cpu[1:] if row[2] in ("mysql", "kafka")],
                         [("before", "mysql-1", "?"), ("before", "kafka-1", "?"), ("after", "mysql-1", "?"), ("after", "kafka-1", "?")])

    def test_cpu_is_sampled_at_load_start_and_end(self):
        # D-132 P4: 부하 구간의 CPU 압력을 내려면 run 앞뒤 말고 J4 와 같은 두 시점에도 떠야 한다.
        rc, output = self.s3(J4_DELAY="1", STUB_K6_SECONDS="3")
        self.assertEqual(rc, 0, output)
        cpu = [line.split("\t") for line in (self.h.out / "s3/c0/c1-cpu.tsv").read_text().splitlines()]
        stages = [row[0] for row in cpu[1:] if row[2] == "order-service"]
        self.assertEqual(stages, ["before", "load_start", "load_end", "after"])
        # ADR-0054: sync 노드 합을 내려고 gateway · user 도 같은 시점에 뜬다.
        self.assertEqual([(row[0], row[3]) for row in cpu[1:] if row[2] in ("gateway", "user-service") and row[0] == "load_end"],
                         [("load_end", "gateway-1"), ("load_end", "gateway-2"), ("load_end", "user-1")])
        epochs = {row[0]: int(row[1]) for row in cpu[1:] if row[2] == "order-service"}
        self.assertLess(epochs["load_start"], epochs["load_end"])

    def test_k6_ending_inside_setup_skips_load_cpu(self):
        rc, output = self.s3(J4_DELAY="30", STUB_K6_SECONDS="0")
        self.assertEqual(rc, 0, output)
        cpu = [line.split("\t") for line in (self.h.out / "s3/c0/c1-cpu.tsv").read_text().splitlines()]
        self.assertEqual([row[0] for row in cpu[1:] if row[2] == "order-service"], ["before", "after"])

    def test_summary_tokens_are_stripped_on_retrieval(self):
        # k6 setup 이 VU 에 넘긴 JWT 가 요약에 실린다. 커밋 전 손 절차로 두었더니 D-124 기록에서 빠졌다(2026-12-08 pruned.tsv).
        self.h.put("k6.json", json.dumps({"setup_data": {"startedAt": "2026-12-15T16:02:48Z",
                                                         "tokens": ["eyJhbGciOiJSUzI1NiJ9.e30.a", "eyJhbGciOiJSUzI1NiJ9.e30.b"]},
                                          "metrics": {"dropped_iterations": {"count": 0}}}, indent=4))
        rc, output = self.s3(J4="0")
        self.assertEqual(rc, 0, output)
        raw = (self.h.out / "s3/c0/c1.json").read_text()
        self.assertNotIn("eyJ", raw)
        summary = json.loads(raw)
        self.assertEqual(summary["setup_data"], {"startedAt": "2026-12-15T16:02:48Z", "tokens_removed": 2})
        self.assertEqual(summary["metrics"], {"dropped_iterations": {"count": 0}})

    def test_partition_lag_is_sampled_through_drain(self):
        rc, output = self.s3(J4="0", STUB_DRAIN_LAG_CALLS="6")
        self.assertEqual(rc, 0, output)
        times = dict(line.split("\t") for line in (self.h.out / "s3/c0/c1-times.tsv").read_text().splitlines())
        lag = [line.split("\t") for line in (self.h.out / "s3/c0/c1-lag-partitions.tsv").read_text().splitlines()[1:]]
        self.assertTrue([r for r in lag if r[1] == "g1" and int(r[0]) >= int(times["t1"]) and r[6] == "3"], output)

    def test_db_account_and_rtt_samples(self):
        self.h.put("ps-account.txt", "stmt\tpeekcart_product\t10.4.0.7\tstatement/sql/commit\t10\t5000\t0\n"
                                     "file\t-\t-\twait/io/file/sql/binlog\t3\t900\t0\n"
                                     "깨진 줄\n")
        rc, output = self.s3(J4="0", J4_DELAY="1", RTT_AFTER="0", STUB_K6_SECONDS="3")
        self.assertEqual(rc, 0, output)
        ps = [line.split("\t") for line in (self.h.out / "s3/c0/c1-ps.tsv").read_text().splitlines()]
        self.assertEqual(ps[0], ["stage", "epoch", "kind", "user", "host", "event", "count", "timer_ps", "lock_ps"])
        self.assertEqual([(r[0], r[2], r[4], r[6]) for r in ps[1:]],
                         [("before", "stmt", "10.4.0.7", "10"), ("before", "file", "-", "3"),
                          ("after", "stmt", "10.4.0.7", "10"), ("after", "file", "-", "3")])
        rtt = [line.split("\t") for line in (self.h.out / "s3/c0/c1-rtt.tsv").read_text().splitlines()]
        self.assertEqual(rtt[0], ["stage", "epoch", "service", "pod", "target", "usec"])
        self.assertEqual(sorted({(r[0], r[3], r[4], r[5]) for r in rtt[1:]}),
                         [(stage, pod, target, "250") for stage in ("before", "load")
                          for pod in ("order-1", "product-1") for target in ("kafka", "mysql")])

    def test_unreadable_db_and_rtt_are_question_marks(self):
        self.h.put("ps-account.txt", "")
        rc, output = self.s3(J4="0", J4_DELAY="1", RTT_AFTER="0", STUB_K6_SECONDS="2", STUB_RTT_FAIL="1")
        self.assertEqual(rc, 0, output)
        ps = [line.split("\t") for line in (self.h.out / "s3/c0/c1-ps.tsv").read_text().splitlines()[1:]]
        self.assertEqual([(r[0], r[2:]) for r in ps], [("before", ["?"] * 7), ("after", ["?"] * 7)])
        rtt = [line.split("\t") for line in (self.h.out / "s3/c0/c1-rtt.tsv").read_text().splitlines()[1:]]
        self.assertTrue(rtt)
        self.assertEqual({r[5] for r in rtt}, {"?"})

    def test_rtt_load_sample_skipped_when_k6_ends_before_it(self):
        rc, output = self.s3(J4="0", J4_DELAY="30", STUB_K6_SECONDS="0")
        self.assertEqual(rc, 0, output)
        rtt = (self.h.out / "s3/c0/c1-rtt.tsv").read_text().splitlines()[1:]
        self.assertEqual({line.split("\t")[0] for line in rtt}, {"before"})

    def test_mysql_sampler_starts_with_k6(self):
        harness = Harness(extra_stubs=("sleep",))
        self.addCleanup(harness.close)
        rc, output = harness.run("d078-s3-run.sh", SESSION_DIR=str(harness.out), CONFIG="c0", RUN="c1", MODE="contend",
                                 GW_IP="10.0.0.9", MYSQL_SAMPLE="1", J4_DELAY="0")
        self.assertEqual(rc, 0, output)
        sample = (harness.out / "s3/c0/c1-mysql-sample.txt").read_text()
        self.assertEqual((sample.count("## status before"), sample.count("## sample "), sample.count("## status after")),
                         (1, 7, 1))
        rc, output = harness.run("d078-s3-run.sh", SESSION_DIR=str(harness.out), CONFIG="c0", RUN="c2", MODE="contend",
                                 GW_IP="10.0.0.9", J4_DELAY="0")
        self.assertEqual(rc, 0, output)
        self.assertFalse((harness.out / "s3/c0/c2-mysql-sample.txt").exists())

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

    def stockout_scene(self):
        # 초기 재고 3, 주문 5건: 1~3 판매, 4~5 재고 부족 거절(docs/plans/D-131.md §3.2).
        self.h.put("stockout-product.txt", "initial\t3\ninv_summary\t10\t0\ninv\t7\t0\n"
                   + "".join(f"res\t{i}\tRESERVED\t7\t1\n" for i in (1, 2, 3))
                   + "".join(f"res\t{i}\tFAILED\t7\t1\n" for i in (4, 5)))
        self.h.put("stockout-order.txt", "".join(f"ord\t{i}\tPENDING\t1\n" for i in (1, 2, 3))
                   + "".join(f"ord\t{i}\tCANCELLED\t0\n" for i in (4, 5)))

    def test_stockout_run_sets_stock_before_load_and_judges(self):
        self.stockout_scene()
        rc, output = self.s3(J4="0", RUN="x1", STOCK="3")
        self.assertEqual(rc, 0, output)
        calls = self.h.calls()
        sql = [c for c in calls if c.startswith("sql:")]
        self.assertEqual(sql, ["sql:reset-product:SET@stock=3;", "sql:verify:SET@initial_stock=3;",
                               "sql:stockout-product:SET@initial_stock=3;", "sql:stockout-order:-",
                               "sql:reset-order:-", "sql:reset-product:-"])
        self.assertLess(calls.index("sql:reset-product:SET@stock=3;"), calls.index("k6"))
        self.assertLess(calls.index("k6"), calls.index("sql:verify:SET@initial_stock=3;"))
        self.assertEqual((self.h.out / "s3/c0/x1-stock-start.txt").read_text(), "1000\t3\t0\n")
        verdict = (self.h.out / "s3/c0/x1-stockout.txt").read_text()
        self.assertIn("판정: 위반 없음", verdict)
        self.assertTrue(verdict.endswith("exit 0\n"), verdict)
        self.assertIn("--- 재고 소진 판정 ---", output)

    def test_without_stock_no_stockout_and_no_variables(self):
        rc, output = self.s3(J4="0")
        self.assertEqual(rc, 0, output)
        self.assertEqual([c for c in self.h.calls() if c.startswith("sql:")],
                         ["sql:verify:-", "sql:reset-order:-", "sql:reset-product:-"])
        self.assertEqual(sorted(p.name for p in (self.h.out / "s3/c0").glob("c1-stock*")), [])
        self.assertNotIn("재고 소진 판정", output)

    def test_stock_start_mismatch_aborts_before_load(self):
        rc, output = self.s3(J4="0", RUN="x1", STOCK="3", STUB_START_STOCK="100000")
        self.assertEqual(rc, 4, output)
        self.assertNotIn("k6", self.h.calls())
        self.assertIn("부하 전 재고 설정 실패: 최소 재고 '100000' ≠ STOCK 3", output)

    def test_invalid_stock_is_rejected(self):
        for value in ("abc", "0", "-5", "1e3"):
            rc, output = self.s3(J4="0", STOCK=value)
            self.assertEqual(rc, 1, (value, output))
            self.assertIn("STOCK 은 양의 정수여야 한다", output)
        self.assertEqual(self.h.calls(), [])

    def test_lag_probe_pod_outside_broker_and_five_second_cadence(self):
        # 조회에 2초가 걸려도 표본 시작은 5초마다다. 조회 뒤 5초를 쉬면 약 7초 간격이 된다(2026-12-15 세션 w1 은 13~25초).
        rc, output = self.s3(J4="0", STUB_K6_SECONDS="14", STUB_LAG_SECONDS="2")
        self.assertEqual(rc, 0, output)
        calls = self.h.calls()
        self.assertLess(calls.index("lag-probe-apply"), calls.index("lag-probe-wait"))
        self.assertLess(calls.index("lag-probe-wait"), calls.index("k6"))
        self.assertEqual((self.h.state / "lag-target").read_text(), "pod/kafka-lag-probe kafka:29092")
        epochs = sorted({int(line.split("\t")[0]) for line in
                         (self.h.out / "s3/c0/c1-lag-partitions.tsv").read_text().splitlines()[1:]})
        self.assertGreaterEqual(len(epochs), 3, epochs)
        self.assertTrue(all(4 <= b - a <= 6 for a, b in zip(epochs, epochs[1:])), epochs)

    def test_lag_probe_not_ready_aborts_before_load(self):
        rc, output = self.s3(J4="0", STUB_LAG_PROBE_FAIL="1")
        self.assertEqual(rc, 6, output)
        self.assertNotIn("k6", self.h.calls())
        self.assertIn("lag 표본용 도구 Pod(pod/kafka-lag-probe)가 준비되지 않았다", output)

    def test_role_placement_mismatch_aborts_before_load(self):
        self.h.put("placement-pods.txt", "pod\torder-1\tsync\tn-sync\npod\tproduct-1\t\tn-sync\n"
                                         "pod\tpayment-1\tconsumer\tn-sync\npod\tuser-1\tsync\t\n")
        rc, output = self.s3(J4="0")
        self.assertEqual(rc, 7, output)
        self.assertNotIn("k6", self.h.calls())
        self.assertIn("역할 배치가 맞지 않는다: product-1(선택자 없음, 노드 n-sync=sync) "
                      "payment-1(선택자 consumer, 노드 n-sync=sync) user-1(선택자 sync, 노드 미배치)", output)

    def test_dry_run_prints_stockout(self):
        rc, output = self.s3(DRY_RUN="1", RUN="x1", STOCK="1000")
        self.assertEqual(rc, 0)
        self.assertIn("재고 소진 run: 부하 전 재고 1000 ->", output)

    def test_without_j4_no_j4_file(self):
        rc, output = self.s3(J4="0")
        self.assertEqual(rc, 0, output)
        self.assertFalse((self.h.out / "s3/c0/c1-j4.tsv").exists())
        self.assertIn("## dlq product by exception_type", (self.h.out / "s3/c0/c1-counts.txt").read_text())



class ExportTest(unittest.TestCase):
    """D-128 P4: d078-s3-export.sh 의 d128 항목과 종료 코드."""

    def test_d128_item_and_exit_code_counts_failures(self):
        h = Harness()
        self.addCleanup(h.close)
        s3 = h.out / "s3/c0"
        s3.mkdir(parents=True)
        (s3 / "c1-times.tsv").write_text("t0\t100\nt1\t200\nt_outbox0\t210\nt_full\t300\nk6_exit\t0\n")
        base = {"SESSION_DIR": str(h.out), "CONFIG": "c0", "JVM_RUN": "c2"}
        # 마지막 run 이 JVM_RUN 이 아니어도 실패가 없으면 0 이다(D-124 S5 의 거짓 exit 1).
        rc, output = h.run("d078-s3-export.sh", RUNS="c1", **base)
        self.assertEqual(rc, 0, output)
        self.assertEqual(h.calls(), ["export:d078-5", "export:d078-5-drain", "export:d078-6"])
        rc, output = h.run("d078-s3-export.sh", RUNS="c1 c9", D128="1", STUB_EXPORT_FAIL="d128", **base)
        self.assertEqual(rc, 2, output)                     # d128 실패 1 + c9 시각 없음 1
        self.assertEqual(h.calls()[-4:], ["export:d078-5", "export:d078-5-drain", "export:d078-6", "export:d128"])
        self.assertIn("!! export 실패: d128 c1", output)
        self.assertIn("!! c9: 시각이 없다", output)


if __name__ == "__main__":
    unittest.main()
