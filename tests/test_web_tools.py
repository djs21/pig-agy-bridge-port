from __future__ import annotations
import os, tempfile, time, unittest
from pathlib import Path
from bridge_kernel.config.load import load_config
from bridge_slices.tools.web_tools import (ALLOWED_TOOLS, DEADLINE_MS, MAX_OUTPUT_BYTES, MAX_QUERY_CHARS, QUOTA_NOTE,
    WEB_AGENT_PREFIX, register_web_tools, run_web_agent, sweep_stale_web_agents, validate_url, validate_web_query,
    web_agent_md, web_tool_schemas)

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
mode = os.environ.get("FAKE_WEB_MODE", "ok")
open(os.environ["FAKE_WEB_ARGV"], "w").write("\n".join(sys.argv[1:]))
def emit(o): sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
if mode == "ok":
    emit({"event": "step_update", "step_update": {"step_index": 1, "state": "DONE", "step_type": "tool", "tool_name": "search_web"}})
    emit({"event": "result", "result": {"status": "SUCCESS", "response": "cited answer"}})
elif mode == "old_ok_status":
    emit({"event": "step_update", "step_update": {"step_type": "tool", "state": "OK", "tool_name": "search_web"}})
    emit({"event": "result", "result": {"status": "OK", "response": "old answer"}})
elif mode == "bad_tool":
    emit({"event": "step_update", "step_update": {"step_type": "tool", "state": "ACTIVE", "tool_name": "write_file"}})
elif mode == "no_tool":
    emit({"event": "result", "result": {"status": "SUCCESS", "response": "unobserved answer"}})
elif mode == "error":
    emit({"event": "result", "result": {"status": "ERROR", "response": "x"}})
elif mode == "empty":
    emit({"event": "step_update", "step_update": {"step_type": "tool", "state": "DONE", "tool_name": "read_url_content"}})
    emit({"event": "result", "result": {"status": "SUCCESS", "response": ""}})
elif mode == "huge":
    emit({"event": "result", "result": {"status": "SUCCESS", "response": "x" * 100}})
    sys.stdout.write(" " * (3 * 1024 * 1024) + "\n"); sys.stdout.flush()
elif mode == "slow":
    time.sleep(30)
'''


class WebToolsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); root = Path(self.tmp.name)
        self.bin = root / "fake_web"; self.bin.write_text(FAKE); os.chmod(self.bin, 0o755)
        self.argv = root / "argv"; self.agents = root / "agents"; self.agents.mkdir()
        self.cwd = root / "work"; self.cwd.mkdir()
        self.env_saved = os.environ.copy()
        os.environ["AGY_AGENTS_ROOT"] = str(self.agents); os.environ["FAKE_WEB_ARGV"] = str(self.argv)
        os.environ["FAKE_WEB_MODE"] = "ok"
        self.cfg = load_config()

    def tearDown(self):
        os.environ.clear(); os.environ.update(self.env_saved); self.tmp.cleanup()

    def test_schema_validation_and_agent_md(self):
        schemas = web_tool_schemas()
        self.assertEqual([s["name"] for s in schemas], ["agy_web_search", "agy_read_url"])
        self.assertIn(QUOTA_NOTE, schemas[0]["description"])
        self.assertEqual(validate_web_query({"query": " hello "})[0], "hello")
        self.assertIn("non-empty", validate_web_query({})[1])
        self.assertIn("exceeds", validate_web_query({"query": "x" * (MAX_QUERY_CHARS + 1)})[1])
        self.assertEqual(validate_url({"url": "https://example.com/a"})[0], "https://example.com/a")
        self.assertIn("http", validate_url({"url": "file:///etc/passwd"})[1])
        self.assertIn("http", validate_url({"url": "javascript:alert(1)"})[1])
        self.assertIsNotNone(validate_url({"url": "notaurl"})[1])
        md = web_agent_md("agent1")
        self.assertIn("name: agent1", md); self.assertIn("  - search_web", md); self.assertIn("  - read_url_content", md)
        self.assertIn("Use no other tools", md); self.assertNotIn("run_command", md)
        self.assertEqual(len(ALLOWED_TOOLS), 2)

    def test_ok_old_status_disallowed_no_tool_error_empty(self):
        agents_args = dict(bin=str(self.bin), agents_root=self.agents, cwd=str(self.cwd))
        ok = run_web_agent(prompt="hello", gated_tool="search_web", **agents_args)
        self.assertTrue(ok["ok"]); self.assertEqual(ok["response"], "cited answer")
        argv = Path(self.argv).read_text().splitlines()
        for tok in ["--agent", "--print", "hello", "--mode", "plan", "--output-format", "stream-json", "--disable-slash-commands"]:
            self.assertIn(tok, argv)
        agent_arg = argv[argv.index("--agent") + 1]; self.assertTrue(agent_arg.startswith(WEB_AGENT_PREFIX))
        self.assertFalse((self.agents / agent_arg).exists())
        os.environ["FAKE_WEB_MODE"] = "old_ok_status"
        r = run_web_agent(prompt="q", gated_tool="search_web", **agents_args)
        self.assertTrue(r["ok"]); self.assertEqual(r["response"], "old answer")
        os.environ["FAKE_WEB_MODE"] = "bad_tool"
        r = run_web_agent(prompt="q", gated_tool="search_web", **agents_args)
        self.assertFalse(r["ok"]); self.assertIn("disallowed tool: write_file", r["error"]); self.assertEqual(list(self.agents.iterdir()), [])
        os.environ["FAKE_WEB_MODE"] = "no_tool"
        r = run_web_agent(prompt="q", gated_tool="search_web", **agents_args)
        self.assertFalse(r["ok"]); self.assertIn("no observed search_web step", r["error"])
        os.environ["FAKE_WEB_MODE"] = "error"
        self.assertIn("status ERROR", run_web_agent(prompt="q", gated_tool="search_web", **agents_args)["error"])
        os.environ["FAKE_WEB_MODE"] = "empty"
        self.assertIn("empty response", run_web_agent(prompt="q", gated_tool="read_url_content", **agents_args)["error"])

    def test_output_cap_timeout_abort_and_sweep(self):
        agents_args = dict(bin=str(self.bin), agents_root=self.agents, cwd=str(self.cwd))
        os.environ["FAKE_WEB_MODE"] = "huge"
        r = run_web_agent(prompt="q", gated_tool="search_web", max_output_bytes=MAX_OUTPUT_BYTES, **agents_args)
        self.assertFalse(r["ok"]); self.assertIn("2 MiB", r["error"])
        os.environ["FAKE_WEB_MODE"] = "slow"
        t0 = time.time()
        r = run_web_agent(prompt="q", gated_tool="search_web", timeout_ms=200, **agents_args)
        self.assertLess(time.time() - t0, 3); self.assertFalse(r["ok"])
        import threading
        sig = threading.Event(); res = {}
        def call(): res["r"] = run_web_agent(prompt="q", gated_tool="search_web", timeout_ms=5000, signal_obj=sig, **agents_args)
        t = threading.Thread(target=call); t.start(); time.sleep(0.2); sig.set(); t.join(3)
        self.assertFalse(res["r"]["ok"])
        # sweep: dead pid and old orphan removed; live and foreign kept
        root = Path(self.tmp.name) / "sweep"; root.mkdir()
        dead = root / (WEB_AGENT_PREFIX + "dead"); dead.mkdir(); (dead / ".pid").write_text("999999999")
        live = root / (WEB_AGENT_PREFIX + "live"); live.mkdir(); (live / ".pid").write_text(str(os.getpid()))
        old = root / (WEB_AGENT_PREFIX + "old"); old.mkdir(); os.utime(old, (time.time() - 90000, time.time() - 90000))
        foreign = root / "other"; foreign.mkdir()
        removed = sweep_stale_web_agents(root, prefix=WEB_AGENT_PREFIX)
        self.assertEqual(removed, 2)
        self.assertFalse(dead.exists()); self.assertFalse(old.exists()); self.assertTrue(live.exists()); self.assertTrue(foreign.exists())

    def test_registration_gating_and_commands(self):
        calls = []
        class API:
            def register_tool(self, schema, execute): calls.append(schema["name"])
        self.assertEqual(register_web_tools(API(), self.cfg, bin=str(self.bin), agents_root=self.agents), [])
        self.cfg.web_tools = True
        out = register_web_tools(API(), self.cfg, bin=str(self.bin), agents_root=self.agents, cwd=str(self.cwd))
        self.assertEqual([o["schema"]["name"] for o in out], ["agy_web_search", "agy_read_url"])
        self.assertEqual(calls, ["agy_web_search", "agy_read_url"])
        search = out[0]["execute"]
        os.environ["FAKE_WEB_MODE"] = "ok"
        r = search({"query": "latest news"})
        self.assertIn("cited answer", r["content"][0]["text"])
        r = search({"query": ""}); self.assertTrue(r["isError"]); self.assertIn("non-empty", r["content"][0]["text"])
        read = out[1]["execute"]
        r = read({"url": "ftp://x"}); self.assertTrue(r["isError"]); self.assertIn("http", r["content"][0]["text"])
        os.environ["FAKE_WEB_MODE"] = "bad_tool"
        r = search({"query": "q"}); self.assertTrue(r["isError"]); self.assertIn("failed", r["content"][0]["text"])


if __name__ == "__main__": unittest.main()
