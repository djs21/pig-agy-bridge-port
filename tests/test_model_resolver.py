from __future__ import annotations
import unittest
from bridge_slices.turn.model_resolver import (apply_session_config, available_efforts, resolve_effort,
                                        resolve_model, resolve_request)

CATALOG = [
    {"id": "gemini-3-8-flash", "full": "gemini-3.8-flash", "base": "gemini-3.8-flash",
     "thinkingLevelMap": {"low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh"}},
    {"id": "claude-sonnet-5-5", "full": "claude-sonnet-5.5", "thinkingLevelMap": {"low": "low", "high": "high"}},
]


class FakeConn:
    def __init__(self): self.calls = []
    def set_config_option(self, sid, cid, val): self.calls.append((sid, cid, val))


class ResolverTest(unittest.TestCase):
    def test_resolve_by_id_full_base_and_default(self):
        self.assertEqual(resolve_model("gemini-3-8-flash", CATALOG)["full"], "gemini-3.8-flash")
        self.assertEqual(resolve_model("claude-sonnet-5.5", CATALOG)["id"], "claude-sonnet-5-5")
        self.assertEqual(resolve_model("gemini-3.8-flash", CATALOG)["id"], "gemini-3-8-flash")
        self.assertEqual(resolve_model("unknown", CATALOG, "claude-sonnet-5.5")["id"], "claude-sonnet-5-5")
        self.assertEqual(resolve_model("unknown", CATALOG)["id"], "gemini-3-8-flash")
        self.assertIsNone(resolve_model("x", []))

    def test_efforts_and_missing_tiers(self):
        self.assertEqual(available_efforts(CATALOG[0]), ["low", "medium", "high", "xhigh"])
        self.assertEqual(resolve_effort("xhigh", None, CATALOG[0]), "xhigh")
        self.assertEqual(resolve_effort("medium", None, CATALOG[1]), "high")
        self.assertIsNone(resolve_effort("off", None, CATALOG[0]))
        self.assertEqual(resolve_effort("high", None, {"thinkingLevelMap": {"high": "off"}}), None)
        self.assertEqual(resolve_effort("high", None, {"thinkingLevelMap": {"high": "xhigh"}}), "xhigh")
        self.assertEqual(resolve_effort(None, "low", CATALOG[0]), "low")

    def test_resolve_request_and_apply(self):
        res = resolve_request("claude-sonnet-5-5", "low", CATALOG)
        self.assertEqual(res["config"], [("model", "claude-sonnet-5.5"), ("thought_level", "low")])
        off = resolve_request("gemini-3-8-flash", "off", CATALOG)
        self.assertEqual(off["config"], [("model", "gemini-3.8-flash")])
        conn = FakeConn()
        applied = apply_session_config(conn, "s1", res)
        self.assertEqual(len(applied), 2)
        self.assertEqual(conn.calls, [("s1", "model", "claude-sonnet-5.5"), ("s1", "thought_level", "low")])
        with self.assertRaises(ValueError):
            resolve_request("x", "medium", [])


if __name__ == "__main__":
    unittest.main()
