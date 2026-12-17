from __future__ import annotations
import json, unittest
from pathlib import Path
from scripts.parity_check import run

ROOT = Path(__file__).resolve().parent.parent

class ParityTest(unittest.TestCase):
    def test_report_is_current(self):
        report = json.loads((ROOT / "docs/parity-report.json").read_text())
        self.assertGreaterEqual(report["checked"], 20)
        self.assertEqual(report["diffs"], [])
        ts_dir = Path("/tmp/pig-agy-bridge")
        if (ts_dir / "src").is_dir():
            fresh = run(ts_dir)
            self.assertEqual(fresh["diffs"], [], fresh["diffs"])

if __name__ == "__main__": unittest.main()
