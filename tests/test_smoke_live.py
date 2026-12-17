from __future__ import annotations
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).parent.parent

class SmokeLiveTest(unittest.TestCase):
    def test_skipped_without_env(self):
        env = {k: v for k, v in os.environ.items() if k not in ("AGY_LIVE_SMOKE", "AGY_BIN")}
        p = subprocess.run([sys.executable, str(ROOT / "scripts/smoke_live.py")], capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(p.returncode, 0)
        d = json.loads(p.stdout)
        self.assertTrue(d["ok"]); self.assertTrue(d["skipped"])
    def test_enabled_missing_binary_skips(self):
        env = dict(os.environ, AGY_LIVE_SMOKE="1", AGY_BIN="/nonexistent/agy", HOME=tempfile.mkdtemp())
        p = subprocess.run([sys.executable, str(ROOT / "scripts/smoke_live.py")], capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(p.returncode, 0)
        d = json.loads(p.stdout); self.assertTrue(d["skipped"]); self.assertIn("not found", d["reason"])

if __name__ == "__main__": unittest.main()
