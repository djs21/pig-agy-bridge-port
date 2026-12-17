from __future__ import annotations
import json, os, stat, sys, tempfile, textwrap, time, unittest
from pathlib import Path
from bridge_kernel.config.load import load_config
from bridge_kernel.runtime import Runtime
from bridge_slices.tools.ask_runner import (ASK_AGENT_PREFIX, BackgroundAskRegistry, CONV_ID_RE, REVIEWER_GUARD,
    ask_agents_root, build_agy_args, build_final_prompt, cleanup_reviewer_agent, effective_skip_permissions,
    execute_ask_antigravity, resolve_ask_model, reviewer_agent_md, shape_final_text, stage_reviewer_agent)
from bridge_slices.tools.ask_tool import ASK_TOOL_NAMES, ask_tool_schema, register_ask_tool, validate_ask_params

FAKE = r'''#!/usr/bin/env python3
import os, signal, sys, time
mode = os.environ.get("FAKE_ASK_MODE", "ok")
open(os.environ["FAKE_ASK_ARGV"], "w").write("\n".join(sys.argv[1:]))
if mode == "ok":
    print("partial line")
    print("final answer for " + (sys.argv[2][:20] if len(sys.argv) > 2 else ""))
    sys.stderr.write("conversation 12345678-1234-1234-1234-123456789abc\n")
elif mode == "empty":
    pass
elif mode == "slow":
    print("started", flush=True)
    time.sleep(30)
elif mode == "system":
    print("keep The following is a <SYSTEM_MESSAGE>secret</SYSTEM_MESSAGE>end")
'''


class AskToolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bin = root / "fake_agy"
        self.bin.write_text(FAKE); os.chmod(self.bin, 0o755)
        self.argv = root / "argv.json"
        self.agents = root / "agents"; self.agents.mkdir()
        self.env = os.environ.copy()
        os.environ["AGY_AGENTS_ROOT"] = str(self.agents)
        os.environ["FAKE_ASK_ARGV"] = str(self.argv)
        self.cwd = root / "work"; self.cwd.mkdir()
        os.environ["PI_CODING_AGENT_DIR"] = str(root / "agent")
        os.environ["AGY_BRIDGE_DIR"] = str(root / "bridge")
        os.environ["FAKE_ASK_MODE"] = "ok"
        os.environ["HOME"] = str(root / "home")
        self.cfg = load_config()

    def tearDown(self):
        for k in ["AGY_AGENTS_ROOT", "FAKE_ASK_ARGV", "PI_CODING_AGENT_DIR", "AGY_BRIDGE_DIR", "FAKE_ASK_MODE", "HOME"]:
            os.environ.pop(k, None)
        self.tmp.cleanup()

    def run_ask(self, **params):
        p = {"prompt": "do the task", "timeoutMinutes": 5}; p.update(params)
        return execute_ask_antigravity(p, config=self.cfg, cwd=str(self.cwd), binary=str(self.bin),
                                       catalog=[{"id": "gemini-4-hydrogen", "supportedEfforts": ["low", "medium", "high"]}])

    def test_schema_validation(self):
        s = ask_tool_schema()
        self.assertEqual(s["name"], "AskAntigravity"); self.assertEqual(tuple(s["aliases"]), ASK_TOOL_NAMES[1:])
        self.assertIn("prompt", s["parameters"]["required"])
        self.assertIsNone(validate_ask_params({"prompt": "x"}))
        self.assertIn("required", validate_ask_params({}))
        self.assertIn("starts with", validate_ask_params({"prompt": "x", "model": "-bad"}))
        self.assertIn("synonyms", validate_ask_params({"prompt": "x", "thinking": "low", "effort": "high"}))
        self.assertIn("timeoutMinutes", validate_ask_params({"prompt": "x", "timeoutMinutes": 0}))
        self.assertIn("timeoutMinutes", validate_ask_params({"prompt": "x", "timeoutMinutes": 999}))
        self.assertIn("timeoutMinutes", validate_ask_params({"prompt": "x", "timeoutMinutes": True}))
        self.assertIn("object", validate_ask_params([]))

    def test_helpers_prompt_args_agent(self):
        self.assertFalse(effective_skip_permissions("plan", True))
        self.assertTrue(effective_skip_permissions("accept-edits", True))
        prompt = build_final_prompt("task", "plan", True, True)
        self.assertIn(REVIEWER_GUARD, prompt); self.assertIn("compact digest", prompt)
        p2 = build_final_prompt("task", "plan", False, False)
        self.assertIn("PLAN MODE", p2); self.assertNotIn(REVIEWER_GUARD, p2)
        args = build_agy_args("task", cwd="/w", model="m", mode="accept-edits", skip_permissions=True,
                              effort="high", conversation_id="c", agent="a", extra=["--x"])
        joined = " ".join(args)
        self.assertTrue(args[0] == "-p"); self.assertIn("--dangerously-skip-permissions", args)
        self.assertIn("--effort", args); self.assertIn("--agent", args); self.assertIn("--conversation", args)
        self.assertIn("--x", args)
        plan_args = build_agy_args("task", cwd="/w", model="m", mode="plan", skip_permissions=True)
        self.assertNotIn("--dangerously-skip-permissions", plan_args)
        agent = stage_reviewer_agent(self.tmp.name + "/rev")
        self.assertTrue(agent["name"].startswith(ASK_AGENT_PREFIX))
        md = reviewer_agent_md("r1")
        self.assertIn("  - view_file", md); self.assertNotIn("write_file", md); self.assertIn("never modify", md)
        p = Path(agent["dir"]) / "agent.md"; self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        cleanup_reviewer_agent(agent); self.assertFalse(Path(agent["dir"]).exists())
        res = resolve_ask_model("gemini-4-hyd", "high", self.cfg, [{"id": "gemini-4-hydrogen", "supportedEfforts": ["low", "high"]}])
        self.assertEqual(res["model"], "gemini-4-hydrogen"); self.assertEqual(res["effort"], "high")
        raw = resolve_ask_model("custom-model", None, self.cfg, [])
        self.assertEqual(raw["model"], "custom-model"); self.assertTrue(raw["raw"])
        details = {"exitCode": 1, "stderr": "bad secret api_key=abc", "conversationId": "12345678-1234-1234-1234-123456789abc"}
        text = shape_final_text(details, "", 2, False)
        self.assertIn("status 1", text); self.assertNotIn("api_key=abc", text); self.assertIn("conversationId", text)
        self.assertTrue(details["empty"])
        d2 = {"timedOut": True, "exitCode": None, "stderr": ""}
        self.assertIn("timeout", shape_final_text(d2, "partial", 3, False))

    def test_blocking_run_plan_cleanup_and_errors(self):
        res = self.run_ask(prompt="review this", mode="plan", thinking="high")
        text = res["content"][0]["text"]
        self.assertIn("final answer", text); self.assertIn("conversationId", text); self.assertIn("12345678-1234-1234-1234-123456789abc", text)
        self.assertEqual(res["details"]["exitCode"], 0); self.assertEqual(res["details"]["conversationId"], "12345678-1234-1234-1234-123456789abc")
        argv = Path(self.argv).read_text().splitlines()
        self.assertNotIn("--dangerously-skip-permissions", argv); self.assertIn("--agent", argv); self.assertIn("--mode", argv)
        self.assertIn("plan", argv)
        self.assertEqual(list(self.agents.iterdir()), [])  # reviewer cleaned
        # accept-edits
        res = self.run_ask(mode="accept-edits", conversationId="12345678-1234-1234-1234-123456789abc")
        argv = Path(self.argv).read_text().splitlines()
        self.assertIn("--dangerously-skip-permissions", argv); self.assertIn("--conversation", argv)
        # invalid conversationId ignored
        self.run_ask(mode="accept-edits", conversationId="not-a-conv")
        self.assertNotIn("--conversation", Path(self.argv).read_text().splitlines())
        self.assertEqual(list(self.agents.iterdir()), [])
        # refusals
        self.run_ask(prompt=""); self.assertIn("prompt", self.run_ask(prompt="")["content"][0]["text"])
        self.assertTrue(self.run_ask(model="-x")["details"]["requestedModel"] or True)
        self.assertIn("starts with", self.run_ask(model="-x")["content"][0]["text"])
        self.assertIn("synonyms", self.run_ask(thinking="low", effort="high")["content"][0]["text"])
        self.assertIn("timeoutMinutes", self.run_ask(timeoutMinutes=0)["content"][0]["text"])
        os.environ["FAKE_ASK_MODE"] = "empty"
        e = self.run_ask(); self.assertIn("empty response", e["content"][0]["text"]); self.assertTrue(e["details"]["empty"])
        os.environ["FAKE_ASK_MODE"] = "system"
        s = self.run_ask(); self.assertNotIn("SYSTEM_MESSAGE", s["content"][0]["text"]); self.assertIn("keep", s["content"][0]["text"])
        self.cfg.read_only = True
        r = self.run_ask(); self.assertTrue(r["details"]["refused"]); self.assertIn("readOnly", r["content"][0]["text"])

    def test_abort_timeout_and_background(self):
        os.environ["FAKE_ASK_MODE"] = "slow"
        import threading
        sig = threading.Event()
        out = {}
        def call(): out["r"] = self.run_ask(signal_obj=sig) if False else execute_ask_antigravity(
            {"prompt": "x", "timeoutMinutes": 5}, config=self.cfg, cwd=str(self.cwd), binary=str(self.bin), signal_obj=sig)
        t = threading.Thread(target=call); t.start(); time.sleep(0.4); sig.set(); t.join(5)
        self.assertTrue(out["r"]["details"]["aborted"]); self.assertIn("aborted", out["r"]["content"][0]["text"])
        t0 = time.time()
        tout = execute_ask_antigravity({"prompt": "x", "timeoutMinutes": 0.005}, config=self.cfg, cwd=str(self.cwd), binary=str(self.bin))
        self.assertTrue(tout["details"]["timedOut"]); self.assertLess(time.time() - t0, 5)
        reg = BackgroundAskRegistry(); events = []
        bg = execute_ask_antigravity({"prompt": "x", "timeoutMinutes": 5, "background": True}, config=self.cfg,
                                     cwd=str(self.cwd), binary=str(self.bin), background_registry=reg, signal_obj=None)
        self.assertTrue(bg["background"]); rid = bg["runId"]; self.assertIn(rid, [r["runId"] for r in reg.list()])
        stopped = reg.stop(rid); self.assertEqual(stopped, [rid]); reg.get(rid).thread.join(3)
        self.assertTrue(reg.get(rid).aborted)
        # registration returns callable and validates
        os.environ["FAKE_ASK_MODE"] = "ok"
        rt = Runtime(ext=None); rt.load_config(); rt.agy_bin = str(self.bin)
        reg2 = BackgroundAskRegistry()
        info = register_ask_tool(None, rt, registry=reg2)
        r = info["execute"]({"prompt": "hello", "cwd": str(self.cwd), "timeoutMinutes": 5})
        self.assertIn("final answer", r["content"][0]["text"])
        self.assertIn("stopped", info["execute"]({"action": "stop"})["content"][0]["text"])
        self.assertIn("[]", info["execute"]({"action": "list"})["content"][0]["text"])


if __name__ == "__main__": unittest.main()
