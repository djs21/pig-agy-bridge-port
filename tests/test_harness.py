from __future__ import annotations
import unittest
from tests.helpers import FakeCtx, FakeExt, fixture_json
from bridge_kernel.runtime import get_session_id, get_cwd, notify


class HarnessTest(unittest.TestCase):
    def test_fixture_and_fakes(self):
        init = fixture_json("acp", "initialize.json")
        self.assertEqual(init["method"], "initialize")
        ctx = FakeCtx()
        self.assertEqual(get_session_id(ctx), "sess-1")
        self.assertEqual(get_cwd(ctx), "/workspace")
        notify(ctx, "hello")
        self.assertEqual(ctx.fake_ui.notifications, [("info", "hello")])
        ext = FakeExt()
        ext.tool("t", "d", {}, lambda c, a: None)
        ext.command("c", "d", lambda a, c: None)
        self.assertEqual(len(ext.tools), 1)
        self.assertIn("c", ext.commands)


if __name__ == "__main__":
    unittest.main()
