from __future__ import annotations
import json, tempfile, unittest
from datetime import datetime, timezone
from pathlib import Path
from bridge_slices.profile import quota, usage
from tests.helpers import fixture


class QuotaTest(unittest.TestCase):
    def test_parse_usage_and_format(self):
        report = quota.parse_agy_usage_json(fixture("quota", "usage.json").read_text())
        self.assertEqual(report["groups"][0]["name"], "Gemini")
        self.assertEqual(len(report["groups"][0]["buckets"]), 2)
        legacy = quota.parse_agy_usage_json(fixture("quota", "usage_legacy.json").read_text())
        self.assertEqual(legacy["groups"][0]["buckets"][0]["remainingFraction"], 0.5)
        with self.assertRaises(ValueError):
            quota.parse_agy_usage_json(fixture("quota", "usage_invalid.json").read_text())
        with self.assertRaises(ValueError):
            quota.parse_agy_usage_json("not json")
        text = quota.format_agy_quota_report(report, datetime(2026, 12, 17, 14, 0))
        self.assertIn("Antigravity quota", text)
        self.assertIn("5-hour limit", text)
        self.assertLess(text.index("5-hour limit"), text.index("Weekly limit"))
        self.assertEqual(len(quota.quota_bar(1.0)), 20)
        self.assertEqual(quota.quota_bar(0.0), "░" * 20)

    def test_fetch_live_uses_expected_args_and_failure(self):
        seen = []
        def spawner(binary, args, timeout):
            seen.append((binary, args, timeout))
            return fixture("quota", "usage.json").read_text()
        report = quota.fetch_agy_quota("/bin/agy", spawner=spawner)
        self.assertIsNotNone(report)
        self.assertEqual(seen[0][0], "/bin/agy")
        self.assertEqual(seen[0][1][:2], ["--print", "/usage"])
        self.assertIsNone(quota.fetch_agy_quota("/bin/agy", spawner=lambda b, a, t: ""))

    def test_herdr_snapshot_fresh_stale_broken(self):
        now_ms = 1765975200000  # matches fresh fixture timestamp (2025? computed by fixture)
        with tempfile.TemporaryDirectory() as home:
            d = Path(home) / "kontainer-config" / "agy-alpha" / ".gemini" / "antigravity-cli" / "herdr-usagebar" / "sessions"
            d.mkdir(parents=True)
            for name in ("session_fresh.json", "session_stale.json", "session_broken.json"):
                (d / name).write_text(fixture("quota", "herdr", name).read_text())
            snap = usage.read_herdr_snapshot("alpha", now_ms=1765975300000, home=Path(home))
            self.assertIsNotNone(snap)
            self.assertTrue(snap["fresh"])
            self.assertEqual(snap["email"], "user@example.com")
            self.assertEqual(snap["planTier"], "AI Pro")
            self.assertEqual([b["id"] for b in snap["buckets"]], ["gemini-5h", "gemini-weekly"])
            # Far in the future -> stale.
            stale = usage.read_herdr_snapshot("alpha", now_ms=1765975200000 + 5 * 3600 * 1000, home=Path(home))
            self.assertFalse(stale["fresh"])
            self.assertIsNone(usage.read_herdr_snapshot("missing", now_ms=now_ms, home=Path(home)))

    def test_profile_quota_snapshot_live_stale_and_failure_isolation(self):
        fixture_ms = 1765975200000
        with tempfile.TemporaryDirectory() as home:
            d = Path(home) / "kontainer-config" / "agy-alpha" / ".gemini" / "antigravity-cli" / "herdr-usagebar" / "sessions"
            d.mkdir(parents=True)
            (d / "s.json").write_text(fixture("quota", "herdr", "session_fresh.json").read_text())
            live_calls = []
            def live(binary):
                live_calls.append(binary)
                return quota.parse_agy_usage_json(fixture("quota", "usage.json").read_text())
            fresh = usage.fetch_profile_quota("alpha", now_ms=fixture_ms + 1000, home=Path(home), live_fetcher=live)
            self.assertEqual(fresh["source"], "snapshot")
            self.assertEqual(live_calls, [])
            stale_ms = fixture_ms + 5 * 3600 * 1000
            live_res = usage.fetch_profile_quota("alpha", now_ms=stale_ms, home=Path(home), live_fetcher=live)
            self.assertEqual(live_res["source"], "live")
            self.assertEqual(len(live_calls), 1)
            self.assertTrue(live_calls[0].endswith("agy-alpha"))
            # Live failure falls back to stale snapshot.
            stale = usage.fetch_profile_quota("alpha", now_ms=stale_ms, home=Path(home), live_fetcher=lambda b: None)
            self.assertEqual(stale["source"], "snapshot-stale")
            self.assertIn("live /usage failed", stale["error"])
            # No snapshot at all -> none, and failure of one profile does not break others.
            results = usage.fetch_profiles_quota(["beta", "alpha"], now_ms=stale_ms, home=Path(home),
                                                 live_fetcher=lambda b: None if "beta" in b else quota.parse_agy_usage_json(fixture("quota", "usage.json").read_text()))
            self.assertEqual(results[0]["source"], "none")
            self.assertEqual(results[1]["source"], "live")
            text = usage.format_profiles_quota(results, "alpha", datetime(2026, 12, 17, 14, 0))
            self.assertIn("agy-beta", text)
            self.assertIn("> agy-alpha", text)
            self.assertIn("unavailable", text)


if __name__ == "__main__":
    unittest.main()
