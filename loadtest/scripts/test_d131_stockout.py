#!/usr/bin/env python3
"""d131-stockout.py 판정 시험 (docs/plans/D-131.md 검증 방법 P3).

기준 장면: 초기 재고 1,000, 상품 1,000개, 주문 1,200건이 상품 7 에 수량 1로 몰렸다. 1~1000 은 판매, 1001~1200 은 재고 부족
거절이다. 시험마다 한 군데를 바꿔 판정이 그 조건만 가르는지 본다.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "d131-stockout.py"


class Scene:
    def __init__(self):
        self.initial = 1000
        self.products = 1000
        self.negative = 0
        self.inv = {7: 0}
        # order_id -> (원장 상태 또는 None, 품목 [(product_id, 수량)])
        self.res = {i: ("RESERVED", [(7, 1)]) for i in range(1, 1001)}
        self.res.update({i: ("FAILED", [(7, 1)]) for i in range(1001, 1201)})
        # order_id -> (상태, 예약 확정)
        self.orders = {i: ("PENDING", True) for i in range(1, 1001)}
        self.orders.update({i: ("CANCELLED", False) for i in range(1001, 1201)})
        self.product_dlq = {}
        self.order_dlq = {}

    def write(self, prefix):
        lines = [f"initial\t{self.initial}", f"inv_summary\t{self.products}\t{self.negative}"]
        lines += [f"inv\t{p}\t{s}" for p, s in sorted(self.inv.items())]
        for order_id, (status, items) in sorted(self.res.items()):
            if status is None:
                continue
            lines += [f"res\t{order_id}\t{status}\t{p}\t{q}" for p, q in items] or [f"res\t{order_id}\t{status}\tNULL\tNULL"]
        lines += [f"dlq\t{t}\t{n}" for t, n in sorted(self.product_dlq.items())]
        Path(f"{prefix}-stockout-product.tsv").write_text("\n".join(lines) + "\n")
        lines = [f"ord\t{i}\t{s}\t{1 if c else 0}" for i, (s, c) in sorted(self.orders.items())]
        lines += [f"dlq\t{t}\t{n}" for t, n in sorted(self.order_dlq.items())]
        Path(f"{prefix}-stockout-order.tsv").write_text("\n".join(lines) + "\n")


class StockoutJudgeTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="d131-")
        self.addCleanup(self.directory.cleanup)
        self.prefix = str(Path(self.directory.name) / "x1")
        self.scene = Scene()

    def judge(self):
        self.scene.write(self.prefix)
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), self.prefix], capture_output=True, text=True)
        return result.returncode, result.stdout

    def line(self, output, label):
        return next(line for line in output.splitlines() if line.startswith(label))

    def test_all_pass(self):
        rc, out = self.judge()
        self.assertEqual(rc, 0, out)
        self.assertIn("통과", self.line(out, "K1"))
        self.assertIn("통과", self.line(out, "K2"))
        self.assertIn("재고 부족 거절 200 = 주문 1200 − 판매 원장 1000", self.line(out, "K3"))
        self.assertIn("  판매 × PENDING 확정\t1000", out)
        self.assertIn("  재고 부족 × CANCELLED\t200", out)
        self.assertTrue(out.rstrip().endswith("판정: 위반 없음"))

    def test_rejected_while_stock_left_breaks_k1(self):
        self.scene.res[1000] = ("FAILED", [(7, 1)])
        self.scene.orders[1000] = ("CANCELLED", False)
        self.scene.inv[7] = 1
        rc, out = self.judge()
        self.assertEqual(rc, 1, out)
        self.assertIn("위반 (판매 999", self.line(out, "K1"))
        self.assertIn("통과", self.line(out, "K2"))

    def test_negative_stock_breaks_k2(self):
        self.scene.negative = 1
        rc, out = self.judge()
        self.assertEqual(rc, 1, out)
        self.assertIn("위반 (음수 재고 행 1", self.line(out, "K2"))

    def test_stock_drop_not_matching_holding_breaks_k2(self):
        self.scene.inv[7] = -1
        rc, out = self.judge()
        self.assertEqual(rc, 1, out)
        self.assertIn("판매 상품 재고 감소 1001 · 판매 원장 수량 1000", self.line(out, "K2"))

    def test_other_product_change_breaks_k2(self):
        self.scene.inv[8] = 999
        rc, out = self.judge()
        self.assertEqual(rc, 1, out)
        self.assertIn("다른 상품 재고 변화 1개 [8]", self.line(out, "K2"))

    def test_out_of_stock_order_not_cancelled_breaks_k3(self):
        self.scene.orders[1001] = ("PENDING", True)
        rc, out = self.judge()
        self.assertEqual(rc, 1, out)
        self.assertIn("어긋난 분류 재고 부족 × PENDING 확정 1", self.line(out, "K3"))

    def test_unprocessed_without_dlq_breaks_k3(self):
        self.scene.res[1200] = (None, [])
        self.scene.orders[1200] = ("PENDING", False)
        rc, out = self.judge()
        self.assertEqual(rc, 1, out)
        self.assertIn("미처리 1 ≠ product DLQ order.created 0", self.line(out, "K3"))

    def test_unprocessed_matching_dlq_is_pending_not_violation(self):
        # 1199 는 아직 PENDING, 1200 은 5분 타임아웃으로 취소돼 product 에 tombstone 이 생겼다.
        self.scene.res[1199] = (None, [])
        self.scene.orders[1199] = ("PENDING", False)
        self.scene.res[1200] = ("CANCEL_REQUESTED", [])
        self.scene.orders[1200] = ("CANCELLED", False)
        self.scene.product_dlq = {"order.created": 2}
        rc, out = self.judge()
        self.assertEqual(rc, 0, out)
        self.assertIn("거절 외 미결 2건 (재고 부족 거절 198, order.created DLQ 미처리 2", self.line(out, "K3"))

    def test_result_dlq_explains_unconfirmed_sale(self):
        self.scene.orders[1] = ("PENDING", False)
        rc, out = self.judge()
        self.assertEqual(rc, 1, out)
        self.assertIn("order 반영 대기 1 > order DLQ stock.reservation.result 0", self.line(out, "K3"))
        self.scene.order_dlq = {"stock.reservation.result": 1}
        rc, out = self.judge()
        self.assertEqual(rc, 0, out)
        self.assertIn("예약 결과 DLQ 로 order 반영 대기 1", self.line(out, "K3"))

    def test_released_sale_counts_as_sold(self):
        self.scene.res[1] = ("RELEASED", [(7, 1)])
        self.scene.orders[1] = ("CANCELLED", True)
        self.scene.inv[7] = 1
        rc, out = self.judge()
        self.assertEqual(rc, 0, out)
        self.assertIn("통과 (판매 1000, 그중 반환 원장 1건", self.line(out, "K1"))
        self.assertIn("판매 상품 재고 감소 999 · 판매 원장 수량 999", self.line(out, "K2"))

    def test_empty_items_failure_breaks_k3(self):
        self.scene.res[1200] = ("FAILED", [])
        rc, out = self.judge()
        self.assertEqual(rc, 1, out)
        self.assertIn("품목 없음 × CANCELLED 1", self.line(out, "K3"))

    def test_ledger_without_order_breaks_k3(self):
        self.scene.res[5000] = ("FAILED", [(7, 1)])
        rc, out = self.judge()
        self.assertEqual(rc, 1, out)
        self.assertIn("order 에 없는 원장 1", self.line(out, "K3"))

    def test_demand_not_exceeding_stock_is_invalid(self):
        self.scene.initial = 1200
        rc, out = self.judge()
        self.assertEqual(rc, 2, out)
        self.assertIn("무효: 주문 1200 이 초기 재고 1200 이하", out)
        self.assertNotIn("K1", out)

    def test_two_sold_products_is_invalid(self):
        self.scene.res[1] = ("RESERVED", [(8, 1)])
        rc, out = self.judge()
        self.assertEqual(rc, 2, out)
        self.assertIn("판매 상품이 2개다(contend 가 아니다): [7, 8]", out)

    def test_malformed_or_missing_input_is_exit_2(self):
        self.scene.write(self.prefix)
        Path(f"{self.prefix}-stockout-product.tsv").write_text("0\n")
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), self.prefix], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("입력 오류: product 원자료 형식 오류", result.stdout)
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), self.prefix + "-none"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("입력 오류: 읽지 못함", result.stdout)


if __name__ == "__main__":
    unittest.main()
