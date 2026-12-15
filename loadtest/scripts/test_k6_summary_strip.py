"""k6-summary-strip.py: setup_data.tokens 를 개수로 바꾸고 다른 바이트는 두는지."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "k6-summary-strip.py"
spec = importlib.util.spec_from_file_location("k6_summary_strip", SCRIPT)
strip_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(strip_module)

SUMMARY = """{
    "setup_data": {
        "startedAt": "2026-12-15T16:02:48Z",
        "tokens": [
            "eyJhbGciOiJSUzI1NiJ9.e30.a",
            "eyJhbGciOiJSUzI1NiJ9.e30.b"
        ]
    },
    "metrics": {
        "dropped_iterations": {
            "count": 0
        }
    }
}
"""


class StripTest(unittest.TestCase):
    def test_tokens_become_count_and_other_bytes_stay(self):
        new, count = strip_module.strip(SUMMARY)
        self.assertEqual(count, 2)
        head, tail = SUMMARY.split('"tokens": [', 1)
        self.assertTrue(new.startswith(head + '"tokens_removed": 2'))
        self.assertTrue(new.endswith(tail.split("]", 1)[1]))
        self.assertEqual(json.loads(new)["setup_data"], {"startedAt": "2026-12-15T16:02:48Z", "tokens_removed": 2})

    def test_already_stripped_or_tokenless_is_unchanged(self):
        stripped, _ = strip_module.strip(SUMMARY)
        self.assertEqual(strip_module.strip(stripped), (stripped, None))
        self.assertEqual(strip_module.strip("{}"), ("{}", None))

    def test_cli_rewrites_file_and_fails_on_broken_json(self):
        with tempfile.TemporaryDirectory() as directory:
            good, broken = Path(directory) / "c1.json", Path(directory) / "c2.json"
            good.write_text(SUMMARY)
            broken.write_text('{"setup_data": ')
            result = subprocess.run([sys.executable, str(SCRIPT), str(good), str(broken)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertNotIn("eyJ", good.read_text())
            self.assertIn("토큰 2개 제거", result.stdout)
            self.assertIn("토큰 제거 실패", result.stdout)
            self.assertEqual(broken.read_text(), '{"setup_data": ')


if __name__ == "__main__":
    unittest.main()
