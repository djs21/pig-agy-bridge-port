from __future__ import annotations
import json, os, tempfile, unittest
from datetime import datetime
from pathlib import Path
from bridge_kernel.logging import DailyLogger, scrub_value
from bridge_kernel.redact import redact_text


class LoggingTest(unittest.TestCase):
    def test_redaction_patterns(self):
        text = "Authorization: Bearer abcdef1234567890 api key AIzaSyA1234567890abcd url https://user:pass@x.y/z token=supersecret"
        out = redact_text(text)
        for secret in ("abcdef1234567890", "AIzaSyA1234567890abcd", "user:pass", "supersecret"):
            self.assertNotIn(secret, out)
        self.assertIn("<redacted>", out)

    def test_scrub_keys_and_values(self):
        data = {"token": "abc", "headers": [{"value": "x"}], "nested": {"msg": "Bearer abcdef12345678901234567890"}}
        out = scrub_value(data)
        self.assertEqual(out["token"], "[redacted]")
        self.assertEqual(out["headers"], "[redacted]")
        self.assertNotIn("abcdef12345678901234567890", json.dumps(out))

    def test_daily_logger_levels_redaction_and_retention(self):
        with tempfile.TemporaryDirectory() as d:
            log = DailyLogger(d, debug=False, now=lambda: datetime(2026, 12, 17))
            log.log("routine", {"x": 1}, "info")
            self.assertFalse(log.today_path().exists())
            log.log("failure", {"msg": "Bearer abcdef12345678901234567890", "api_key": "sk-abcdefghijklmnop"}, "error")
            text = log.today_path().read_text()
            self.assertIn("failure", text)
            self.assertNotIn("abcdefghijklmnop", text)
            self.assertNotIn("abcdef12345678901234567890", text)
            debug = DailyLogger(d, debug=True, now=lambda: datetime(2026, 12, 17))
            debug.log("routine", None, "info")
            self.assertIn("routine", log.today_path().read_text())
            old = Path(d) / "2020-01-01.ndjson"; old.write_text("x"); oldtime = 1
            os.utime(old, (oldtime, oldtime))
            DailyLogger(d, debug=True, retention_days=14).log("x", None, "info")
            self.assertFalse(old.exists())


if __name__ == "__main__":
    unittest.main()
