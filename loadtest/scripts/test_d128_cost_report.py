#!/usr/bin/env python3
"""d128-cost-report.py 합성 입력 검사 (docs/plans/D-128.md §6.2).

idle 차감(net), MySQL 의 문장 밖 몫, GKE 대조의 10% 경계와 결측 표시를 본다.
"""
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("d128_cost_report", SCRIPTS / "d128-cost-report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)

PS = 10**12
N = 100


def build(directory, order_load=1100, gke_order=None):
    out = Path(directory)
    (out / "idle").mkdir()
    (out / "load").mkdir()
    (out / "load.txt").write_text(f"load_start\t0\norders\t{N}\n")
    # idle 10초에 MySQL 0.1코어(1e6µs), 부하 20초에 1.5e6µs 를 더 쓴다. order 는 idle 0.
    cpu = ["stage\tepoch\tservice\tusage_usec",
           "idle_start\t0\tmysql\t0", "idle_end\t10\tmysql\t1000000",
           "load_start\t100\tmysql\t5000000", "load_end\t120\tmysql\t8000000",
           "idle_start\t0\torder-service\t0", "idle_end\t10\torder-service\t0",
           "load_start\t100\torder-service\t0", "load_end\t120\torder-service\t1000000"]
    (out / "cpu.tsv").write_text("\n".join(cpu) + "\n")
    head = "USER\tEVENT_NAME\tCOUNT_STAR\tSUM_TIMER_WAIT\tSUM_CPU_TIME\tSUM_LOCK_TIME\tSUM_ROWS_EXAMINED"
    # idle 10초에 문장 100개 · CPU 0.1초, 부하 20초에 order_load 개 · CPU 1.2초
    (out / "idle" / "by-user.tsv").write_text(
        head + f"\npeekcart_order\tstatement/sql/select\t100\t{PS // 5}\t{PS // 10}\t0\t0\n")
    (out / "load" / "by-user.tsv").write_text(
        head + f"\npeekcart_order\tstatement/sql/select\t{order_load}\t{2 * PS}\t{PS * 12 // 10}\t0\t0\n")
    (out / "load" / "by-digest.tsv").write_text(
        "SCHEMA_NAME\tCOUNT_STAR\tSUM_TIMER_WAIT\tSUM_CPU_TIME\tSUM_LOCK_TIME\tSUM_ROWS_EXAMINED\tSUM_ROWS_SENT\t"
        f"DIGEST_TEXT\npeekcart_order\t{order_load}\t{2 * PS}\t{PS * 12 // 10}\t0\t0\t0\tSELECT * FROM `orders`\n")
    if gke_order is not None:
        gke = out / "gke-s1-ps.tsv"
        gke.write_text("stage\tepoch\tkind\tuser\thost\tevent\tcount\ttimer_ps\tlock_ps\n"
                       f"before\t0\tstmt\tpeekcart_order\t10.0.0.1\tstatement/sql/select\t5\t0\t0\n"
                       f"after\t0\tstmt\tpeekcart_order\t10.0.0.1\tstatement/sql/select\t{5 + gke_order}\t0\t0\n"
                       f"after\t0\tstmt\tpeekcart_payment\t10.0.0.2\tstatement/sql/select\t10\t0\t0\n")
    return out


def run(out, gke=None):
    stream = io.StringIO()
    report.report(out, gke, stream)
    return stream.getvalue()


class CostReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="d128-cost-")
        self.addCleanup(self.tmp.cleanup)

    def test_net_subtracts_idle_rate_over_load_window(self):
        text = run(build(self.tmp.name))
        # MySQL: 부하 3e6µs, idle 률 1e5µs/s × 20초 = 2e6µs 를 빼면 1e6µs ÷ 100건 = 10ms
        self.assertIn("CPU\tmysql\t30.00\t10.00\t0.100\t0.150", text)
        self.assertIn("CPU\torder-service\t10.00\t10.00\t0.000\t0.050", text)

    def test_statement_cpu_and_outside_share(self):
        text = run(build(self.tmp.name))
        # 문장 CPU net: 1.2 - 0.1/10*20 = 1.0초 ÷ 100건 = 10ms = MySQL net 전부
        self.assertIn("계정\tpeekcart_order\t11.00\t9.00\t20.00\t10.00", text)
        self.assertIn("MySQL\tnet 10.00ms/주문 = 문장 CPU 10.00ms(100%) + 문장 밖 0.00ms(0%)", text)
        self.assertIn("digest\tpeekcart_order\t11.00\t12.000\t120%", text)

    def test_uncollected_statement_cpu_is_unknown_not_outside(self):
        """CPU consumer 가 꺼져 SUM_CPU_TIME 이 모두 0 이면 '문장 밖 100%' 가 아니라 미판정이다."""
        out = build(self.tmp.name)
        for path in (out / "load" / "by-user.tsv", out / "load" / "by-digest.tsv"):
            path.write_text(path.read_text().replace(f"\t{PS * 12 // 10}\t", "\t0\t"))
        text = run(out)
        self.assertIn("문장 CPU 를 모으지 못했다", text)
        self.assertNotIn("문장 밖", text)
        self.assertIn("계정\tpeekcart_order\t11.00\t9.00\t20.00\t?", text)
        self.assertIn("digest\tpeekcart_order\t11.00\t?\t?", text)

    def test_gke_comparison_boundary(self):
        # 로컬 11.00/주문, GKE 10.00/주문이면 차이가 정확히 10% 다. 경계는 '같음' 쪽이다(10% 를 넘어야 차이)
        same = run(build(self.tmp.name, gke_order=10 * report.GKE_ORDERS),
                   Path(self.tmp.name) / "gke-s1")
        self.assertRegex(same, r"대조\tpeekcart_order\t11\.00\t10\.00\t\+10%\t같음")
        self.assertIn("대조\tpeekcart_payment\t?\t0.00\t?\t?", same)

    def test_gke_gap_is_flagged(self):
        with tempfile.TemporaryDirectory() as other:
            text = run(build(other, gke_order=8 * report.GKE_ORDERS), Path(other) / "gke-s1")
        self.assertIn("대조\tpeekcart_order\t11.00\t8.00\t+38%\t차이", text)


if __name__ == "__main__":
    unittest.main()
