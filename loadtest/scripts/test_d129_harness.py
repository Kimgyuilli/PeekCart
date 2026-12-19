#!/usr/bin/env python3
"""Local checks only — d129-run.sh 를 가짜 kubectl · gcloud · curl 로 끝까지 돌린다(docs/plans/D-129.md §검증 방법 P7).

    python3 -B loadtest/scripts/test_d129_harness.py -v

대역 방식은 test_d124_harness.py 와 같다. PATH 앞에 대역을 두고, 대역은 STUB_STATE 의 파일과 환경 변수로 응답하며
calls.log 에 호출을 남긴다. 실제 d129-verify.py 가 대역이 내준 덤프를 판정한다.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parents[1]

STUB = textwrap.dedent(r'''
    import os, sys, time
    from pathlib import Path

    state = Path(os.environ["STUB_STATE"])
    name, args = STUB_NAME, sys.argv[1:]
    joined = " ".join(args)

    def log(entry):
        with open(state / "calls.log", "a") as handle:
            handle.write(entry + "\n")

    def read(file):
        return (state / file).read_text()

    if name == "sleep":
        time.sleep(0.02)
        sys.exit(0)
    if name == "curl":
        print('{"status":"success","data":{"resultType":"matrix","result":[]}}')
        sys.exit(0)
    if name == "gcloud":
        if "scp" in args:
            Path(args[args.index("scp") + 2]).write_text(read("k6.json"))
        else:
            log("k6")
            if not os.environ.get("STUB_NO_LOAD_START"):
                print("level=info msg=LOAD_START source=console")
            print("부하 판정: 유효. (대역)")
        sys.exit(0)

    # kubectl
    if "apply" in args:
        log("apply " + args[args.index("-f") + 1])
        sys.exit(0)
    if "wait" in args:
        log("wait " + next(a for a in args[args.index("wait") + 1:] if not a.startswith("--")))
        sys.exit(int(os.environ.get("STUB_PROBE_WAIT_EXIT", "0")))
    if "delete" in args:
        log("delete-pod")
        sys.exit(0)
    if "get" in args:
        if "metadata.name" in joined:
            print(next(a for a in args if a.startswith("app=")).split("=", 1)[1] + "-pod", end="")
        elif "metadata.uid" in joined:
            print("uid-" + args[args.index("pod") + 1], end="")
        elif "imageID" in joined:
            print("img@sha256:before", end="")
        elif "restartCount" in joined:
            print(os.environ.get("STUB_STUB_RESTARTS", "0"), end="")
        else:
            print("NAME READY")
        sys.exit(0)
    if "exec" in args:
        if "printenv" in args:
            print(os.environ["STUB_TOSS_URL"])
        elif "deploy/pg-stub" in args:
            code = args[-1]
            if "__health" in code:
                print(200)
            elif "DELETE" in code:
                log("stub-clear")
                print("cleared")
            else:
                print(read("ledger.json"))
        elif "df" in args:
            print("Filesystem 1048576-blocks Used Available Capacity Mounted\n/dev/x 10000 100 9000 2% /data")
        elif "kafka-consumer-groups.sh" in joined:
            log("lag " + args[args.index("exec") + 1] + " " + args[args.index("--bootstrap-server") + 1])
            print("GROUP TOPIC PARTITION CURRENT-OFFSET LOG-END-OFFSET LAG\n"
                  + os.environ.get("STUB_LAG", "g1 order.created 0 5 5 0"))
        elif "curl" in args:
            # 부를 때마다 리스너 타이머가 10건 · 0.2초씩 는다 — 앞뒤 차분이 10건, 레코드당 20ms 가 된다.
            pod = args[args.index("exec") + 1]
            counter = state / ("curl-" + pod)
            n = int(counter.read_text()) + 1 if counter.exists() else 1
            counter.write_text(str(n))
            print(f'process_start_time_seconds{{application="x"}} 1.0E9\n'
                  f'spring_kafka_listener_seconds_count{{name="g-0",result="success"}} {10 * n}\n'
                  f'spring_kafka_listener_seconds_sum{{name="g-0",result="success"}} {0.2 * n}')
        elif "mysql" in args:
            sql = args[-1] if "-e" in args else sys.stdin.read()

            if os.environ.get("STUB_MYSQL_FAIL") and os.environ["STUB_MYSQL_FAIL"] in sql:
                sys.exit(1)

            def table(text):
                # 실제 mysql 처럼: -N 이면 머리줄 없이 행만, 아니면 행이 있을 때만 머리줄과 행. 빈 표는 아무것도 내지 않는다.
                header, *rows = text.splitlines()
                if rows:
                    print("\n".join(rows if "-N" in args else [header] + rows))
            if "status IN ('WAITING_STOCK'" in sql:
                print(os.environ.get("STUB_OPEN", "0"))
            elif "status='PENDING'" in sql:
                print("0")
            elif "negative_stock_rows" in sql:
                print("negative_stock_rows\n0")
            elif "DELETE FROM" in sql:
                log("reset " + sql.split("DELETE FROM", 1)[1].split(";")[0].strip())
            elif "FROM payment_approvals" in sql:
                table(read("approvals.tsv"))
            elif "FROM order_compensations" in sql:
                table("order_id\treason\tstatus")
            elif "FROM orders" in sql:
                table(read("orders.tsv"))
            elif "FROM payments" in sql:
                table(read("payments.tsv"))
            elif "FROM payment_refunds" in sql:
                table("order_id\tstatus")
            elif "FROM stock_reservations" in sql:
                table(read("reservations.tsv"))
        sys.exit(0)
    sys.exit(0)
''')

# 주문 2건: ok(과금 성립) · cfail(확정 거절). d129-verify 가 통과로 판정하는 정상 run 이다.
FIXTURE = {
    "ledger.json": json.dumps({"calls": [
        {"method": "POST", "path": "/v1/payments/confirm", "paymentKey": "e2e-ok-1"},
        {"method": "POST", "path": "/v1/payments/confirm", "paymentKey": "e2e-cfail-2"}]}),
    "orders.tsv": "order_id\tstatus\n1\tPAYMENT_COMPLETED\n2\tCANCELLED\n",
    "payments.tsv": "order_id\tstatus\n1\tAPPROVED\n2\tFAILED\n",
    "approvals.tsv": "order_id\tpayment_key\tstatus\tgeneration\tfailure_code\trequested_at\tresolved_at\n"
                     "1\te2e-ok-1\tSUCCEEDED\t1\tNULL\t2026-12-15 10:00:00.000000\t2026-12-15 10:00:01.000000\n"
                     "2\te2e-cfail-2\tFAILED\t1\tREJECT_CARD_COMPANY\t2026-12-15 10:00:00.000000\t2026-12-15 10:00:02.000000\n",
    "reservations.tsv": "order_id\tstatus\n1\tCONFIRMED\n2\tRELEASED\n",
    # k6 setup 이 VU 에 넘긴 JWT 가 요약에 실린다. 러너가 회수 직후 걷어낸다(k6-summary-strip.py).
    "k6.json": json.dumps({"setup_data": {"startedAt": "2026-12-15T10:00:00Z", "tokens": ["eyJhbGciOiJSUzI1NiJ9.e30.sig1", "eyJhbGciOiJSUzI1NiJ9.e30.sig2"]},
                           "metrics": {"iterations": {"count": 2}}}, indent=4),
}
STUB_URL = "http://pg-stub:8080/v1"


class Harness:
    def __init__(self):
        self.directory = tempfile.TemporaryDirectory(prefix="d129-harness-")
        self.path = Path(self.directory.name)
        self.state, self.bin, self.out = self.path / "state", self.path / "bin", self.path / "out"
        for d in (self.state, self.bin, self.out):
            d.mkdir()
        for file, text in FIXTURE.items():
            (self.state / file).write_text(text)
        stub = self.bin / "stub.py"
        stub.write_text(f"#!{sys.executable}\n" + STUB)
        for name in ("kubectl", "gcloud", "curl", "sleep"):
            target = self.bin / name
            target.write_text(f"#!{sys.executable}\nimport runpy\n"
                              f"runpy.run_path({str(stub)!r}, init_globals={{'STUB_NAME': {name!r}}}, run_name='__main__')\n")
            target.chmod(0o755)

    def calls(self):
        log = self.state / "calls.log"
        return log.read_text().splitlines() if log.exists() else []

    def run(self, **env):
        base = {"SESSION_DIR": str(self.out), "RUN": "r1", "IMAGE": "before", "MIX": "basic", "GW_IP": "10.0.0.9",
                "STUB_TOSS_URL": STUB_URL, "DRAIN_LIMIT": "30"}
        environment = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", STUB_STATE=str(self.state), **{**base, **env})
        with open(self.path / "stdout.txt", "w") as stdout:
            result = subprocess.run(["bash", str(SCRIPTS / "d129-run.sh")], cwd=ROOT, env=environment,
                                    stdout=stdout, stderr=subprocess.STDOUT, timeout=120)
        return result.returncode, (self.path / "stdout.txt").read_text()

    def produced(self, suffix):
        return self.out / "d129" / "before" / ("r1" + suffix)


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.directory.cleanup)

    def test_guard_stops_before_load_when_payment_points_at_real_pg(self):
        code, out = self.h.run(STUB_TOSS_URL="https://api.tosspayments.com/v1")
        self.assertEqual(code, 6, out)
        self.assertNotIn("k6", self.h.calls(), "가드 실패인데 부하를 걸었다")
        self.assertIn("실제 Toss", self.h.produced("-guard.txt").read_text())

    def test_normal_run_collects_verifies_and_resets(self):
        code, out = self.h.run()
        self.assertEqual(code, 0, out)
        calls = self.h.calls()
        self.assertEqual(calls.count("k6"), 1)
        self.assertLess(calls.index("stub-clear"), calls.index("k6"), "부하 전에 stub 기록을 비워야 한다")
        resets = [c for c in calls if c.startswith("reset ")]
        self.assertEqual(len(resets), 3, calls)   # order · product · payment
        verdict = json.loads(self.h.produced("-verify.json").read_text())
        self.assertEqual(verdict["classes"], {"CHARGED": 1, "DECLINED": 1})
        meta = json.loads(self.h.produced("-meta.json").read_text())
        self.assertEqual(meta["stub_restart_count"], 0)
        self.assertIsNotNone(meta["backlog_zero_epoch"])
        self.assertNotIn("delete-pod", calls)
        summary = json.loads(self.h.produced(".json").read_text())
        self.assertEqual(summary["setup_data"], {"startedAt": "2026-12-15T10:00:00Z", "tokens_removed": 2})
        self.assertEqual(summary["metrics"], {"iterations": {"count": 2}})

    def test_empty_tables_are_dumped_with_header(self):
        # 환불 · 보상이 없는 run 에서 실제 mysql 은 머리줄도 내지 않는다(2026-12-18 세션 P8, exit 9). 덤프는 머리줄을 직접 쓴다.
        code, out = self.h.run()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.h.produced("-refunds.tsv").read_text(), "order_id\tstatus\n")
        self.assertEqual(self.h.produced("-compensations.tsv").read_text(), "order_id\treason\tstatus\n")
        self.assertEqual(self.h.produced("-orders.tsv").read_text(), FIXTURE["orders.tsv"])

    def test_failed_dump_is_input_error_not_empty_table(self):
        # 질의 실패가 "0행" 으로 읽히면 위반을 놓친다. 머리줄 없이 남겨 대조 입력 오류(exit 9)로 멈춘다.
        code, out = self.h.run(STUB_MYSQL_FAIL="SELECT order_id, status FROM payment_refunds")
        self.assertEqual(code, 9, out)
        self.assertEqual(self.h.produced("-refunds.tsv").read_text(), "")

    def test_pod_kill_is_issued_when_requested(self):
        code, out = self.h.run(POD_KILL_AT="0")
        self.assertEqual(code, 0, out)
        self.assertIn("delete-pod", self.h.calls())
        self.assertTrue(json.loads(self.h.produced("-meta.json").read_text())["pod_kill"])

    def test_pod_kill_waits_for_load_start(self):
        # 삭제 타이머는 k6 setup 끝(LOAD_START)부터 센다. 표지가 없으면 지우지 않는다(2026-12-19b R4 는 setup 중에 지웠다).
        code, out = self.h.run(POD_KILL_AT="0", STUB_NO_LOAD_START="1")
        self.assertEqual(code, 0, out)
        self.assertNotIn("delete-pod", self.h.calls())
        self.assertIn("LOAD_START 없음", self.h.produced("-podkill.tsv").read_text())

    def test_drain_limit_exits_3_after_verifying(self):
        code, out = self.h.run(STUB_OPEN="1", DRAIN_LIMIT="0")
        self.assertEqual(code, 3, out)
        self.assertTrue(self.h.produced("-verify.json").exists(), "배수 제한을 넘겨도 판정은 남겨야 한다")

    def test_stub_restart_makes_run_invalid(self):
        # 시작 0 → 끝 1 이 되게 할 수는 없으니, 대역이 같은 값을 내도 실패하도록 읽지 못하는 값을 준다(읽지 못하면 무효로 친다).
        code, out = self.h.run(STUB_STUB_RESTARTS="?")
        self.assertEqual(code, 8, out)

    def test_listener_time_and_partition_lag_are_recorded(self):
        code, out = self.h.run()
        self.assertEqual(code, 0, out)
        rows = [line.split("\t") for line in self.h.produced("-listener.tsv").read_text().splitlines()]
        self.assertEqual(rows[0][:3], ["service", "pod", "listener"])
        self.assertIn(["payment-service", "payment-service-pod", "g-0", "success", "10", "0.2", "20.00"], rows)
        self.assertIn(["payment-service", "*", "g-0", "success", "10", "0.2", "20.00"], rows)
        self.assertEqual(self.h.produced("-lag-partitions.tsv").read_text().splitlines()[0],
                         "epoch\tgroup\ttopic\tpartition\tcurrent\tlog_end\tlag")

    def test_uncommitted_partition_counts_log_end_as_lag(self):
        # 커밋 전 파티션(CURRENT '-')은 LOG-END 전체가 밀린 양이다. 0 으로 읽으면 배수 완료로 오판한다.
        code, out = self.h.run(STUB_LAG="g1 order.created 0 5 5 0\ng2 order.created 1 - 7 -", DRAIN_LIMIT="0")
        self.assertEqual(code, 3, out)
        drain = [line.split("\t") for line in self.h.produced("-drain.tsv").read_text().splitlines()]
        self.assertEqual(drain[1][2], "7")

    def test_lag_is_sampled_from_probe_pod(self):
        """lag 은 브로커가 아니라 측정 격리 노드의 도구 Pod 에서 잰다(D-128 PR-D). 브로커 안에서 재면 표본 간격이 늘고 브로커가 스로틀된다."""
        code, out = self.h.run()
        self.assertEqual(code, 0, out)
        calls = self.h.calls()
        self.assertLess(calls.index("apply loadtest/k8s/kafka-lag-probe.yml"), calls.index("k6"))
        self.assertLess(calls.index("wait pod/kafka-lag-probe"), calls.index("k6"))
        lags = {c for c in calls if c.startswith("lag ")}
        self.assertEqual(lags, {"lag pod/kafka-lag-probe kafka:29092"})

    def test_probe_not_ready_stops_before_load(self):
        code, out = self.h.run(STUB_PROBE_WAIT_EXIT="1")
        self.assertEqual(code, 6, out)
        self.assertNotIn("k6", self.h.calls(), "도구 Pod 가 없는데 부하를 걸었다")
        self.assertIn("lag 표본용 도구 Pod", self.h.produced("-guard.txt").read_text())

    def test_dry_run_touches_nothing(self):
        code, out = self.h.run(DRY_RUN="1")
        self.assertEqual(code, 0, out)
        self.assertIn("d129-payment-flow.js", out)
        self.assertEqual(self.h.calls(), [])


if __name__ == "__main__":
    unittest.main()
