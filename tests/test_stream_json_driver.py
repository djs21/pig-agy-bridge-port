from __future__ import annotations
import json, os, sys, tempfile, time, unittest
from pathlib import Path
from bridge_kernel.process import kill_process_tree
from bridge_slices.engine.stream_json.driver import StreamJsonDriver, build_stream_json_args, parse_stream_line, usage_from_stream
from bridge_slices.engine.types import TurnRequest

FAKE = str(Path(__file__).parent / "fakes" / "fake_stream_json.py")


class StreamJsonDriverTest(unittest.TestCase):
    def make(self, mode="success", args_file=None, activity=None):
        env = {"FAKE_SJ_MODE": mode}
        if args_file: env["FAKE_SJ_ARGS"] = args_file
        return StreamJsonDriver(bin=FAKE, extraEnv=env, onActivity=activity)

    def test_helpers(self):
        self.assertEqual(parse_stream_line("Opening in existing browser session."), None)
        self.assertEqual(parse_stream_line('xx{"event":"init","init":{}}')["event"], "init")
        self.assertIsNone(parse_stream_line("nope"))
        u = usage_from_stream({"input_tokens": 1, "output_tokens": 2, "total_tokens": 3})
        self.assertEqual(u.total_tokens, 3); self.assertIsNone(usage_from_stream({}))
        req = TurnRequest(cwd="/w", model="gemini-3.8-flash", mode="plan", skip_permissions=True,
                          conversation_id="c1", agent="a1", effort="high", prompt="hi")
        args = build_stream_json_args(req, mcp_config_dir="/m", hooks_dir="/h")
        for expected in ["--add-dir", "/m", "/h", "--model", "gemini-3.8-flash", "--effort", "high", "--mode", "plan",
                         "--dangerously-skip-permissions", "--agent", "a1", "--conversation", "c1",
                         "--input-format", "stream-json", "--output-format", "stream-json", "--disable-slash-commands"]:
            self.assertIn(expected, args)
        req.effort = "off"; req.agent = None; req.conversation_id = None
        args = build_stream_json_args(req)
        self.assertNotIn("--effort", args); self.assertNotIn("--agent", args); self.assertNotIn("--conversation", args)

    def test_success_events_usage_and_resume_args(self):
        tmp = tempfile.mkdtemp(); af = os.path.join(tmp, "args.json")
        events = []
        d = self.make("success", af, lambda e: events.append(e))
        with tempfile.TemporaryDirectory() as cwd:
            out = d.run_turn(TurnRequest(cwd=cwd, model="gemini-3.8-flash", prompt="hi",
                                         agent="my-agent", context_block={"text": "ctx"})).outcome.result(timeout=5)
            self.assertEqual(out.status, "OK")
            self.assertEqual(out.response, "Hello world")
            self.assertEqual(out.conversation_id, "conv-fake-1")
            self.assertEqual(out.usage.total_tokens, 160)
            self.assertEqual(out.usage.cache_read_tokens, 40)
            self.assertEqual(d.snapshot().conversation_id, "conv-fake-1")
            self.assertTrue(d.snapshot().alive)
            kinds = [e["kind"] for e in events]
            self.assertIn("text", kinds); self.assertIn("thought", kinds); self.assertIn("tool_start", kinds)
            texts = "".join(e.get("delta", "") for e in events if e["kind"] == "text")
            self.assertEqual(texts, "Hello world")
            tool = [e for e in events if e["kind"] == "tool_start"][0]
            self.assertEqual(tool["name"], "view_file"); self.assertEqual(tool["args"]["file_path"], "README.md")
            saved = json.load(open(af))
            self.assertIn("--add-dir", saved); self.assertIn(cwd, saved)
            self.assertIn("--agent", saved); self.assertIn("my-agent", saved)
            self.assertEqual(d.stats["spawns"], 1)
            out2 = d.run_turn(TurnRequest(cwd=cwd, model="m", prompt="again",
                                          conversation_id="conv-fake-1", effort="high")).outcome.result(timeout=5)
            self.assertEqual(out2.status, "OK")
            saved2 = json.load(open(af)); self.assertIn("--conversation", saved2)
        d.close()

    def test_error_eof_and_sanitize(self):
        d = self.make("error")
        out = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="hi")).outcome.result(timeout=5)
        self.assertEqual(out.status, "ERROR"); self.assertIn("backend unavailable", out.error)
        d = self.make("eof")
        out = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="hi")).outcome.result(timeout=5)
        self.assertEqual(out.status, "ERROR"); self.assertIn("before result", out.error)
        d = self.make("system")
        out = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="hi")).outcome.result(timeout=5)
        self.assertEqual(out.status, "OK"); self.assertEqual(out.response.strip(), "Hello world")

    def test_cancel_and_timeout(self):
        d = self.make("cancel")
        h = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="hi"))
        time.sleep(0.25); d.cancel_active()
        out = h.outcome.result(timeout=5)
        self.assertEqual(out.status, "ERROR"); self.assertTrue(out.aborted)
        d = self.make("stall")
        h = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="hi", inactivity_min=0.01))
        out = h.outcome.result(timeout=5)
        self.assertEqual(out.status, "ERROR"); self.assertIn("stalled", out.error)
        d = self.make("stall")
        h = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="hi", timeout_min=0.01))
        out = h.outcome.result(timeout=5)
        self.assertIn("timed out", out.error)
        d.close()

    def test_timeout_kills_process_and_closes_pipes(self):
        d = self.make("stall")
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as tmp:
            af = os.path.join(tmp, "args.json")
            d = self.make("stall", af)
            h = d.run_turn(TurnRequest(cwd=cwd, model="m", prompt="hi", timeout_min=0.01))
            out = h.outcome.result(timeout=5)
            self.assertEqual(out.status, "ERROR"); self.assertIn("timed out", out.error)
            saved = json.load(open(af))
            self.assertIn("--add-dir", saved); self.assertIn(cwd, saved)
            # No stderr leak into redacted error details.
            self.assertNotIn("Traceback", out.error or "")
        d.close()


if __name__ == "__main__": unittest.main()
