#!/usr/bin/env python3
"""Local checks only — d129-verify.py 판정이 각 위반을 실제로 잡는지 본다(docs/plans/D-129.md §검증 방법 P5).

    python3 -B loadtest/scripts/test_d129_verify.py -v

정상 fixture 하나를 만들고, 테스트마다 한 군데만 고쳐 그 판정만 바뀌는지 본다.
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("d129_verify", SCRIPTS / "d129-verify.py")
verify_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify_mod)

STOCK_OK = "negative_stock_rows\n0\nstatus\tcnt\nCONFIRMED\t3\nRELEASED\t2\n"


def charged(oid, script, generation=1):
    return {"order": "PAYMENT_COMPLETED", "payment": "APPROVED", "refund": None, "reservation": "CONFIRMED",
            "approval": ("SUCCEEDED", generation, None), "key": "e2e-%s-%d" % (script, oid)}


def declined(oid, script, code, generation=1):
    return {"order": "CANCELLED", "payment": "FAILED", "refund": None, "reservation": "RELEASED",
            "approval": ("FAILED", generation, code), "key": "e2e-%s-%d" % (script, oid)}


class Fixture:
    """한 run 의 정상 산출물. 주문 5건: ok · cslow · chang(조회 확정) · cfail · cpend-void(조회 확정)."""

    def __init__(self):
        self.orders = {
            1: charged(1, "ok"),
            2: charged(2, "cslow"),
            3: charged(3, "chang", generation=2),
            4: declined(4, "cfail", "REJECT_CARD_COMPANY"),
            5: declined(5, "cpend-void", "PG_ABORTED", generation=2),
        }
        self.calls = [{"method": "POST", "path": "/v1/payments/confirm", "paymentKey": o["key"]} for o in self.orders.values()]
        self.calls += [{"method": "GET", "path": "/v1/payments/e2e-chang-3", "paymentKey": "e2e-chang-3"}]
        self.compensations = []
        self.stock = STOCK_OK
        self.meta = {"stub_restart_count": 0, "pod_kill": False, "k6_end_epoch": 1000, "backlog_zero_epoch": 1150}

    def write(self, prefix):
        def tsv(name, header, rows):
            lines = ["\t".join(header)] + ["\t".join("NULL" if v is None else str(v) for v in r) for r in rows]
            Path("%s-%s" % (prefix, name)).write_text("\n".join(lines) + "\n", encoding="utf-8")

        o = self.orders
        tsv("orders.tsv", ["order_id", "status"], [(i, x["order"]) for i, x in o.items()])
        tsv("payments.tsv", ["order_id", "status"], [(i, x["payment"]) for i, x in o.items()])
        tsv("approvals.tsv", ["order_id", "payment_key", "status", "generation", "failure_code", "requested_at", "resolved_at"],
            [(i, x["key"], x["approval"][0], x["approval"][1], x["approval"][2], "2026-12-15 10:00:00.000000",
              None if x["approval"][0] not in ("SUCCEEDED", "FAILED") else "2026-12-15 10:00:0%d.500000" % i)
             for i, x in o.items()])
        tsv("refunds.tsv", ["order_id", "status"], [(i, x["refund"]) for i, x in o.items() if x["refund"]])
        tsv("reservations.tsv", ["order_id", "status"], [(i, x["reservation"]) for i, x in o.items()])
        tsv("compensations.tsv", ["order_id", "reason", "status"], self.compensations)
        Path("%s-ledger.json" % prefix).write_text(json.dumps({"calls": self.calls}), encoding="utf-8")
        Path("%s-stock-verify.txt" % prefix).write_text(self.stock, encoding="utf-8")
        Path("%s-meta.json" % prefix).write_text(json.dumps(self.meta), encoding="utf-8")


class VerifyTest(unittest.TestCase):
    def run_fixture(self, fx):
        with tempfile.TemporaryDirectory() as d:
            prefix = str(Path(d) / "r1")
            fx.write(prefix)
            code = verify_mod.main(["--prefix", prefix])
            result = json.loads(Path(prefix + "-verify.json").read_text(encoding="utf-8")) if code != 3 else None
            return code, result

    def assert_only(self, result, name):
        flagged = {k for k, v in result["violations"].items() if v}
        self.assertEqual(flagged, {name}, result["violations"])

    def test_normal_run_passes(self):
        code, result = self.run_fixture(Fixture())
        self.assertEqual(code, 0, result)
        self.assertEqual(result["classes"], {"CHARGED": 3, "DECLINED": 2})
        self.assertEqual(result["metrics"]["C4_drain_after_k6_s"], 150)
        self.assertIsNotNone(result["metrics"]["C3_approval_latency_p99_s"])

    def test_i1_double_confirm(self):
        fx = Fixture()
        fx.calls.append({"method": "POST", "path": "/v1/payments/confirm", "paymentKey": "e2e-ok-1"})
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 1)
        self.assert_only(result, "I1")

    def test_i2_charged_but_local_failed_without_refund(self):
        fx = Fixture()
        # chang: PG 는 과금했는데 로컬은 실패로 닫았다(조회 확정이 틀린 경우). 상태 묶음은 DECLINED 처럼 보여 I3 는 못 잡는다.
        fx.orders[3] = declined(3, "chang", "PG_ABORTED", generation=2)
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 1)
        self.assertTrue(result["violations"]["I2"], result)

    def test_i2_orphan_refunded_passes(self):
        fx = Fixture()
        fx.orders[1].update(order="CANCELLED", payment="CANCELLED", refund="SUCCEEDED", reservation="RELEASED")
        fx.calls.append({"method": "POST", "path": "/v1/payments/e2e-ok-1/cancel", "paymentKey": "e2e-ok-1"})
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["classes"].get("ORPHAN_REFUNDED"), 1)

    def test_i2_refund_without_stub_cancel(self):
        fx = Fixture()
        fx.orders[1].update(order="CANCELLED", payment="CANCELLED", refund="SUCCEEDED", reservation="RELEASED")
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 1)
        self.assert_only(result, "I2")

    def test_i3_order_paid_but_payment_failed(self):
        fx = Fixture()
        fx.orders[4]["order"] = "PAYMENT_COMPLETED"
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 1)
        self.assert_only(result, "I3")

    def test_i3_order_stuck_after_payment_completed(self):
        fx = Fixture()
        fx.orders[1]["order"] = "PAYMENT_REQUESTED"   # payment.completed 가 DLQ 로 간 경우
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 1)
        self.assert_only(result, "I3")

    def test_i3_stock_mismatch(self):
        fx = Fixture()
        fx.stock = STOCK_OK + "product_id\tfinal_stock\treserved_qty\texpected_stock\tdiff\n7\t99990\t5\t99995\t-5\n"
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 1)
        self.assert_only(result, "I3")

    def test_i4_unresolved(self):
        fx = Fixture()
        fx.orders[3]["approval"] = ("UNRESOLVED", 1, None)
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 1)
        self.assert_only(result, "I4")

    def test_pre_call_stop_is_counted_and_still_violates_i4(self):
        fx = Fixture()
        fx.calls = [c for c in fx.calls if c["paymentKey"] != "e2e-ok-1"]
        fx.orders[1]["approval"] = ("UNRESOLVED", 2, None)
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 1)
        self.assertEqual(result["pre_call_stops"], 1)
        self.assertIn("D-084", result["violations"]["I4"][0])

    def test_invalid_empty_ledger(self):
        fx = Fixture()
        fx.calls = []
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 2)

    def test_invalid_stub_restart(self):
        fx = Fixture()
        fx.meta["stub_restart_count"] = 1
        code, _ = self.run_fixture(fx)
        self.assertEqual(code, 2)

    def test_invalid_closed_without_stub_call(self):
        fx = Fixture()
        fx.calls = [c for c in fx.calls if c["paymentKey"] != "e2e-ok-1"]
        code, result = self.run_fixture(fx)
        self.assertEqual(code, 2)
        self.assertIn("stub 을 거치지 않은 확정", result["invalid"][0])

    def test_invalid_foreign_ledger_key(self):
        fx = Fixture()
        fx.calls.append({"method": "POST", "path": "/v1/payments/confirm", "paymentKey": "e2e-ok-999"})
        code, _ = self.run_fixture(fx)
        self.assertEqual(code, 2)

    def test_input_error_on_missing_column(self):
        with tempfile.TemporaryDirectory() as d:
            prefix = str(Path(d) / "r1")
            Fixture().write(prefix)
            Path(prefix + "-orders.tsv").write_text("order_id\n1\n", encoding="utf-8")
            self.assertEqual(verify_mod.main(["--prefix", prefix]), 3)


if __name__ == "__main__":
    unittest.main()
