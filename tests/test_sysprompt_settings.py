from __future__ import annotations
import json, os, tempfile, time, unittest
from pathlib import Path
from bridge_slices.engine.stream_json.settings import ensure_queued_messages_in_file, QUEUED_MESSAGES_SEND_IMMEDIATELY
from bridge_slices.engine.stream_json.sysprompt import (PI_DOCS_INDEX_PREFIX, PI_OPENING, carrier_scrub_info,
    carrier_safe_body, reset_sysprompt_agent_for_tests, stage_sysprompt_agent, sweep_stale_agents,
    sysprompt_agent_md, sysprompt_agents_root)


class SyspromptSettingsTest(unittest.TestCase):
    def test_scrub_and_md(self):
        body = f"you are {PI_OPENING}\n{PI_DOCS_INDEX_PREFIX}x.md)\nkeep"
        info = carrier_scrub_info(body)
        self.assertTrue(info["opening"]); self.assertTrue(info["docsLine"])
        self.assertNotIn(PI_DOCS_INDEX_PREFIX, info["text"])
        self.assertIn("running inside the pi coding agent harness", info["text"])
        self.assertEqual(carrier_safe_body(f"custom\n{PI_OPENING}"), "custom\nrunning inside the pi coding agent harness")
        md = sysprompt_agent_md("agent-x", body)
        self.assertIn("name: agent-x", md); self.assertIn('description: "', md); self.assertTrue(md.startswith("---\n"))
        self.assertIn("  - run_command", md); self.assertNotIn(PI_DOCS_INDEX_PREFIX, md)
        self.assertEqual(md.count("---"), 2)

    def test_stage_cache_content_addressed_private_and_sweep(self):
        reset_sysprompt_agent_for_tests()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "agents"
            stamp = time.strftime("%Y-%m-%d")
            n1 = stage_sysprompt_agent(f"body one {stamp}", agents_root=root)
            n2 = stage_sysprompt_agent(f"body one {stamp}", agents_root=root)
            n3 = stage_sysprompt_agent(f"body two {stamp}", agents_root=root)
            self.assertTrue(n1.startswith("pi-bridge-sys-")); self.assertEqual(n1, n2); self.assertNotEqual(n1, n3)
            d = root / n1; self.assertTrue((d / "agent.md").is_file()); self.assertEqual((d / ".pid").read_text().strip(), str(os.getpid()))
            self.assertEqual((d.stat().st_mode & 0o777), 0o700)
            self.assertEqual(((d / "agent.md").stat().st_mode & 0o777), 0o600)
            # stale sweep deletes unknown pid and old orphan
            orphan = root / "pi-bridge-sys-dead"; orphan.mkdir(); (orphan / ".pid").write_text("999999999")
            old = root / "pi-bridge-sys-old"; old.mkdir(); (old / ".pid").write_text(str(os.getpid()))
            os.utime(old, (time.time() - 3 * 86400, time.time() - 3 * 86400))
            other = root / "keep-me"; other.mkdir()
            removed = sweep_stale_agents(root)
            self.assertGreaterEqual(removed, 2)
            self.assertFalse(orphan.exists()); self.assertFalse(old.exists()); self.assertTrue(other.exists()); self.assertTrue(d.exists())
            # failed staging returns None (unwritable root file)
            bad = Path(tmp) / "notdir"; bad.write_text("x")
            self.assertIsNone(stage_sysprompt_agent("z", agents_root=bad))
            os.environ["AGY_AGENTS_ROOT"] = str(root)
            try: self.assertEqual(sysprompt_agents_root(), root)
            finally: os.environ.pop("AGY_AGENTS_ROOT", None)

    def test_queued_messages_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.json"
            r = ensure_queued_messages_in_file(p)
            self.assertTrue(r["updated"]); self.assertEqual(r["value"], QUEUED_MESSAGES_SEND_IMMEDIATELY)
            saved = json.loads(p.read_text()); self.assertEqual(saved["queuedMessages"], "send-immediately")
            r2 = ensure_queued_messages_in_file(p); self.assertFalse(r2["updated"])
            p.write_text(json.dumps({"queuedMessages": "queue", "x": 1}))
            self.assertFalse(ensure_queued_messages_in_file(p)["updated"])
            self.assertEqual(json.loads(p.read_text())["queuedMessages"], "queue")
            p.write_text("{bad")
            self.assertFalse(ensure_queued_messages_in_file(p)["updated"])
            self.assertEqual(p.read_text(), "{bad")
            p.write_text("[1]")
            self.assertIn("not an object", ensure_queued_messages_in_file(p)["error"])
            missing = Path(tmp) / "nodir" / "s.json"
            self.assertFalse(ensure_queued_messages_in_file(missing, {"onlyIfDirExists": True})["updated"])
            self.assertFalse(missing.exists())
            self.assertIn("updated", ensure_queued_messages_in_file(Path(tmp) / "a" / "s.json"))


if __name__ == "__main__": unittest.main()
