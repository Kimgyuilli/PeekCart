#!/usr/bin/env python3
"""d128-listener.py 의 차분 · 평균 · 모름 처리 (docs/plans/D-128.md §검증 방법 P2).

    python3 -B loadtest/scripts/test_d128_listener.py
"""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("d128_listener", HERE / "d128-listener.py")
listener = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(listener)

GROUP = "product-svc-order-created-group-0"


def line(service, pod, uid, kind, name, value, result="success"):
    return (f'{service}\t{pod}\t{uid}\tspring_kafka_listener_seconds_{kind}{{application="{service}",exception="none",'
            f'name="{name}",result="{result}"}} {value}\n')


def anchor(service, pod, uid):
    return f'{service}\t{pod}\t{uid}\tprocess_start_time_seconds{{application="{service}"}} 1.0E9\n'


class ListenerReportTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def write(self, name, lines):
        path = os.path.join(self.dir.name, name)
        Path(path).write_text("".join(lines), encoding="utf-8")
        return path

    def rows(self, before, after):
        return {(r[0], r[1], r[2], r[3]): r[4:] for r in listener.report(self.write("b", before), self.write("a", after))}

    def test_delta_and_mean_per_pod_and_total(self):
        before = [anchor("product-service", "p1", "u1"), line("product-service", "p1", "u1", "count", GROUP, 100),
                  line("product-service", "p1", "u1", "sum", GROUP, 2.0),
                  anchor("product-service", "p2", "u2"), line("product-service", "p2", "u2", "count", GROUP, 10),
                  line("product-service", "p2", "u2", "sum", GROUP, 0.5)]
        after = [anchor("product-service", "p1", "u1"), line("product-service", "p1", "u1", "count", GROUP, 300),
                 line("product-service", "p1", "u1", "sum", GROUP, 6.0),
                 anchor("product-service", "p2", "u2"), line("product-service", "p2", "u2", "count", GROUP, 60),
                 line("product-service", "p2", "u2", "sum", GROUP, 3.5)]
        rows = self.rows(before, after)
        self.assertEqual(rows[("product-service", "p1", GROUP, "success")], ("200", "4", "20.00"))
        self.assertEqual(rows[("product-service", "p2", GROUP, "success")], ("50", "3", "60.00"))
        self.assertEqual(rows[("product-service", "*", GROUP, "success")], ("250", "7", "28.00"))

    def test_timer_born_during_run_starts_from_zero(self):
        # 앞 원값에 Pod 는 있으나 타이머가 아직 없다 — run 중 첫 레코드에서 생겼다.
        before = [anchor("payment-service", "q1", "v1")]
        after = [anchor("payment-service", "q1", "v1"), line("payment-service", "q1", "v1", "count", "g-0", 40),
                 line("payment-service", "q1", "v1", "sum", "g-0", 0.8)]
        self.assertEqual(self.rows(before, after)[("payment-service", "q1", "g-0", "success")], ("40", "0.8", "20.00"))

    def test_replaced_or_missing_pod_is_unknown_not_zero(self):
        before = [anchor("order-service", "o1", "old"), line("order-service", "o1", "old", "count", "g-0", 5),
                  line("order-service", "o1", "old", "sum", "g-0", 0.1)]
        after = [anchor("order-service", "o1", "new"), line("order-service", "o1", "new", "count", "g-0", 7),
                 line("order-service", "o1", "new", "sum", "g-0", 0.2),
                 anchor("order-service", "o2", "x"), line("order-service", "o2", "x", "count", "g-0", 9),
                 line("order-service", "o2", "x", "sum", "g-0", 0.3)]
        rows = self.rows(before, after)
        self.assertEqual(rows[("order-service", "o1", "g-0", "success")], ("?", "?", "?"))
        self.assertEqual(rows[("order-service", "o2", "g-0", "success")], ("?", "?", "?"))
        self.assertEqual(rows[("order-service", "*", "g-0", "success")], ("?", "?", "?"))

    def test_results_are_kept_apart_and_zero_records_have_no_mean(self):
        before = [anchor("product-service", "p1", "u1"), line("product-service", "p1", "u1", "count", GROUP, 3, "failure"),
                  line("product-service", "p1", "u1", "sum", GROUP, 0.3, "failure")]
        after = [anchor("product-service", "p1", "u1"), line("product-service", "p1", "u1", "count", GROUP, 3, "failure"),
                 line("product-service", "p1", "u1", "sum", GROUP, 0.3, "failure")]
        self.assertEqual(self.rows(before, after)[("product-service", "p1", GROUP, "failure")], ("0", "0", "-"))

    def test_sign_flip_is_caught(self):
        # 주입: 차분 부호를 뒤집으면 위 시험이 실패해야 한다. 이 시험은 그 실패가 실제로 나는지 본다.
        original = listener.report

        def flipped(before_path, after_path):
            return original(after_path, before_path)

        listener.report = flipped
        try:
            with self.assertRaises(AssertionError):
                self.test_delta_and_mean_per_pod_and_total()
        finally:
            listener.report = original


if __name__ == "__main__":
    unittest.main()
