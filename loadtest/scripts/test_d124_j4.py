#!/usr/bin/env python3
"""d124-j4.py 합성 입력 검사 (docs/plans/D-124.md §8 P5). 클러스터를 부르지 않는다."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CALCULATOR = Path(__file__).with_name("d124-j4.py")
HEADER = ("stage", "epoch", "mode", "pod", "uid", "hikari_usage_sum_s", "hikari_usage_count",
          "publish_success", "orders", "ps_statements", "ps_timer_ps")


def run_rows(load_hold_ms=15.0, load_server_ms=9.0, alone_hold_ms=5.0, alone_server_ms=2.0,
             load_acq=6000, alone_acq=900, published=950, orders=1000, mode="contend"):
    """네 시점의 누계를 만든다. 부하 · 단독 구간의 획득당 점유와 서버 시간이 인자 그대로 나오게 한다."""
    count, hold_s, server_ps, publish, order = 1000, 10.0, 1e12, 100, 0
    rows = []

    def snap(stage, epoch):
        rows.append({"stage": stage, "epoch": epoch, "mode": mode, "pod": "order-1", "uid": "uid-1",
                     "hikari_usage_sum_s": repr(hold_s), "hikari_usage_count": repr(float(count)),
                     "publish_success": repr(float(publish)), "orders": str(order),
                     "ps_statements": "50000", "ps_timer_ps": str(int(server_ps))})

    snap("load_start", 1000)
    count += load_acq
    hold_s += load_acq * load_hold_ms / 1000
    server_ps += load_acq * load_server_ms * 1e9
    publish += published
    order += orders
    snap("load_end", 1060)
    count += 10
    hold_s += 0.05
    server_ps += 10 * 1e9
    snap("alone_start", 1065)
    count += alone_acq
    hold_s += alone_acq * alone_hold_ms / 1000
    server_ps += alone_acq * alone_server_ms * 1e9
    snap("full", 1200)
    return rows


def write(directory, run, rows):
    lines = ["\t".join(HEADER)] + ["\t".join(str(row[key]) for key in HEADER) for row in rows]
    (Path(directory) / f"{run}-j4.tsv").write_text("\n".join(lines) + "\n")


class J4CalculatorTest(unittest.TestCase):
    def calculate(self, runs, *selected):
        with tempfile.TemporaryDirectory(prefix="d124-j4-") as directory:
            for run, rows in runs.items():
                write(directory, run, rows)
            result = subprocess.run([sys.executable, "-I", str(CALCULATOR), directory, *selected],
                                    text=True, capture_output=True, check=True)
        table, _, summary = result.stdout.partition("\n\n")
        lines = table.splitlines()
        header = lines[0].split("\t")
        rows = {cells[0]: dict(zip(header, cells)) for cells in (line.split("\t") for line in lines[1:])}
        return rows, summary

    def verdict(self, **kwargs):
        rows, _ = self.calculate({"c1": run_rows(**kwargs)})
        return rows["c1"]

    def test_db_side_app_side_and_mixed(self):
        # 단독 점유 5ms · 서버 2ms, 부하 점유 15ms(점유비 3). 비율 = (부하 서버 − 2) ÷ 10.
        for load_server_ms, ratio, expected in [(9.1, "0.710", "DB 쪽"), (8.9, "0.690", "혼합"),
                                                (4.9, "0.290", "앱 쪽"), (5.1, "0.310", "혼합"),
                                                (12.0, "1.000", "DB 쪽")]:
            with self.subTest(load_server_ms=load_server_ms):
                row = self.verdict(load_server_ms=load_server_ms)
                self.assertEqual((row["j4"], row["occupancy"], row["ratio"], row["j4_verdict"]),
                                 ("유효", "3.000", ratio, expected))

    def test_occupancy_at_or_below_limit_is_no_growth(self):
        for load_hold_ms, expected in [(5.95, "점유 증가 없음"), (6.05, "DB 쪽")]:
            with self.subTest(load_hold_ms=load_hold_ms):
                # 서버 시간이 점유 증가를 전부 설명하는 경우. 점유비가 1.2 를 넘을 때만 비율로 간다.
                row = self.verdict(load_hold_ms=load_hold_ms, load_server_ms=2.0 + (load_hold_ms - 5.0))
                self.assertEqual(row["j4_verdict"], expected)

    def test_publish_ratio_boundary(self):
        for published, ratio, expected in [(900, "0.900", "발행이 수신을 따라간다"), (899, "0.899", "따라가지 못한다")]:
            with self.subTest(published=published):
                row = self.verdict(published=published, orders=1000)
                self.assertEqual((row["publish"], row["publish_verdict"]), (ratio, expected))

    def test_invalid_runs_are_undecided_not_zero(self):
        few = run_rows(alone_acq=199)
        pod_changed = run_rows()
        pod_changed[3]["uid"] = "uid-2"
        ps_unread = run_rows()
        ps_unread[2]["ps_timer_ps"] = "?"
        hikari_unread = run_rows()
        hikari_unread[1]["hikari_usage_count"] = "?"
        missing = [row for row in run_rows() if row["stage"] != "load_start"]
        reset = run_rows()
        reset[3]["hikari_usage_count"] = "1.0"
        rows, summary = self.calculate({"c1": few, "c2": pod_changed, "c3": ps_unread, "c4": hikari_unread,
                                        "c5": missing, "c6": reset})
        for run, reason in [("c1", "단독 구간 획득 199 < 200"), ("c2", "Pod 변경"),
                            ("c3", "performance_schema 에서 peekcart_order 행을 읽지 못함"),
                            ("c4", "load_end hikari_usage_count='?'"), ("c5", "시점 누락: load_start"),
                            ("c6", "counter 역전")]:
            with self.subTest(run=run):
                self.assertTrue(rows[run]["j4"].startswith("미판정("), rows[run]["j4"])
                self.assertIn(reason, rows[run]["j4"])
                self.assertEqual((rows[run]["ratio"], rows[run]["j4_verdict"]), ("-", "-"))
        # 발행비는 부하 구간만 쓴다. 단독 구간 · 서버 시간이 무효여도 따로 판정한다.
        self.assertEqual(rows["c1"]["publish"], "0.950")
        self.assertEqual(rows["c3"]["publish"], "0.950")
        self.assertTrue(rows["c5"]["publish"].startswith("-"))
        self.assertIn("J4: 미판정 (유효 contend run 없음)", summary)

    def test_publish_unread_value_is_undecided(self):
        rows = run_rows()
        rows[1]["orders"] = "?"
        row = self.calculate({"c1": rows})[0]["c1"]
        self.assertEqual(row["publish"], "-")
        self.assertIn("미판정(load_end orders='?')", row["publish_verdict"])
        self.assertEqual(row["j4"], "유효")

    def test_median_uses_valid_contend_runs_only(self):
        runs = {"c1": run_rows(load_server_ms=9.1), "c2": run_rows(load_server_ms=8.9),
                "c3": run_rows(load_server_ms=9.5), "c4": run_rows(alone_acq=10, load_server_ms=2.5),
                "s1": run_rows(mode="spread", load_server_ms=2.5)}
        _, summary = self.calculate(runs)
        self.assertIn("J4 (유효 contend run 3개 중앙값): 점유비 3.000, 비율 0.710 -> DB 쪽", summary)
        self.assertIn("발행비 (유효 contend run 4개 중앙값): 0.950 -> 발행이 수신을 따라간다", summary)

    def test_selected_runs_only(self):
        runs = {"c1": run_rows(load_server_ms=9.1), "c2": run_rows(load_server_ms=4.9)}
        rows, summary = self.calculate(runs, "c2")
        self.assertEqual(list(rows), ["c2"])
        self.assertIn("-> 앱 쪽", summary)

    def test_multiple_pods_are_summed(self):
        rows = []
        for row in run_rows():
            for pod, share in (("order-1", 0.25), ("order-2", 0.75)):
                split = dict(row, pod=pod, uid=f"uid-{pod}")
                for key in ("hikari_usage_sum_s", "hikari_usage_count", "publish_success"):
                    split[key] = repr(float(row[key]) * share)
                rows.append(split)
        row = self.calculate({"c1": rows})[0]["c1"]
        self.assertEqual((row["occupancy"], row["ratio"], row["publish"]), ("3.000", "0.700", "0.950"))


if __name__ == "__main__":
    unittest.main()
