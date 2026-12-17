from __future__ import annotations
import json, pathlib, unittest
from bridge_slices.engine.acp.events import TextAccumulator, frame_carries_usage, map_stop_reason, map_update
from bridge_slices.engine.acp.frame_pack import HISTORY_URI
from bridge_slices.engine.acp.jsonrpc import JsonRpcSession
from bridge_slices.engine.frame_guard import is_known_noise_line, strip_glued_noise
from bridge_slices.engine.stream_json.driver import parse_stream_line, usage_from_stream
from bridge_slices.mcp.protocol import SERVER_NAME, SERVER_VERSION, McpProtocol, jsonrpc_result, text_content

FIX = pathlib.Path(__file__).parent.parent / "fixtures"


class GoldenFixturesTest(unittest.TestCase):
    def test_stream_json_fixtures(self):
        lines = (FIX / "stream_json/turn.jsonl").read_text().splitlines()
        kinds = []
        conv = None
        usages = []
        for line in lines:
            msg = parse_stream_line(line)
            self.assertIsNotNone(msg)
            if msg["event"] == "init":
                conv = msg["init"]["conversation_id"]
            elif msg["event"] == "step_update":
                step = msg["step_update"]
                u = usage_from_stream(step.get("usage"))
                if u: usages.append(u)
                kinds.append((step.get("step_type"), step.get("state")))
            elif msg["event"] == "result":
                result = msg["result"]; self.assertEqual(result["status"], "SUCCESS")
                self.assertEqual(result["response"], "Hello world")
                self.assertEqual(result["conversation_id"], "conv-sj-1")
                u = usage_from_stream(result["usage"]); self.assertEqual(u.total_tokens, 160)
                self.assertEqual(u.cache_read_tokens, 40); self.assertEqual(u.input_tokens, 100)
        self.assertEqual(conv, "conv-sj-1")
        self.assertEqual(kinds, [("user_input", "ACTIVE"), ("agent_response", "ACTIVE"), ("agent_response", "ACTIVE"),
                                 ("tool", "ACTIVE"), ("agent_response", "DONE")])
        self.assertEqual(usages[0].total_tokens, 160)
        err = [parse_stream_line(l) for l in (FIX / "stream_json/error.jsonl").read_text().splitlines()]
        self.assertEqual(err[1]["result"]["status"], "ERROR")
        self.assertIn("backend unavailable", err[1]["result"]["error"])
        noise_lines = (FIX / "stream_json/noise.log").read_text().strip().splitlines()
        noise = noise_lines[0]
        self.assertTrue(is_known_noise_line(noise)); self.assertIsNone(parse_stream_line(noise))
        glued = noise + json.dumps({"event": "init", "init": {"conversation_id": "x"}})
        self.assertEqual(parse_stream_line(glued)["event"], "init")
        self.assertIsNotNone(strip_glued_noise(glued))
        self.assertEqual(json.loads(noise_lines[1])["init"]["conversation_id"], "conv-sj-3")
        self.assertEqual(json.loads(noise_lines[2])["result"]["response"], "ok")

    def test_acp_updates_and_responses(self):
        events = []
        for line in (FIX / "acp/updates.jsonl").read_text().splitlines():
            msg = json.loads(line)
            self.assertEqual(msg["jsonrpc"], "2.0")
            if msg.get("method") == "session/update":
                mapped = map_update(msg["params"]["update"])
                self.assertIsNotNone(mapped)
                events.append(mapped)
        self.assertEqual([e["kind"] for e in events], ["text", "thought", "tool_start", "tool_done", "usage", "text"])
        self.assertEqual(events[0]["delta"], "Hello "); self.assertEqual(events[-1]["delta"], "world")
        self.assertEqual(events[2]["name"], "read")
        self.assertEqual(events[3]["toolCallId"], "t1")
        acc = TextAccumulator()
        texts = []
        for e in events:
            if e["kind"] == "text":
                out = acc.append(e["delta"])
                if out: texts.append(out)
        self.assertEqual("".join(texts), "Hello world")
        # tool_edit diff fixture mapping
        te = map_update(json.loads((FIX / "acp/tool_edit_update.jsonl").read_text().splitlines()[0])["params"]["update"])
        self.assertEqual(te["kind"], "tool_start"); self.assertEqual(te["name"], "edit")
        self.assertEqual(te["args"]["file_path"], "/workspace/a.py")
        self.assertEqual(te["diff"]["oldText"], "a\n"); self.assertEqual(te["diff"]["newText"], "b\n")
        done = map_update(json.loads((FIX / "acp/tool_edit_update.jsonl").read_text().splitlines()[1])["params"]["update"])
        self.assertEqual(done["kind"], "tool_done")
        for fname in ["initialize", "initialize_response", "session_new", "session_new_response",
                      "session_load", "session_load_response", "prompt", "prompt_response", "cancel", "error"]:
            data = json.loads((FIX / f"acp/{fname}.json").read_text())
            self.assertEqual(data.get("jsonrpc"), "2.0", fname)
        resp = json.loads((FIX / "acp/prompt_response.json").read_text())
        mapped_stop = map_stop_reason(resp["result"]["stopReason"])
        self.assertEqual(mapped_stop["status"], "OK")
        self.assertTrue(frame_carries_usage(resp))
        self.assertEqual(json.loads((FIX / "acp/session_new_response.json").read_text())["result"]["sessionId"], "conv-abc123")

    def test_mcp_fixtures_replay(self):
        tools = json.loads((FIX / "mcp/tools_list_response.json").read_text())["result"]["tools"]
        calls = []
        proto = McpProtocol(list_tools=lambda: tools, call_tool=lambda n, a: calls.append((n, a)) or text_content("hi\n"))
        init = json.loads((FIX / "mcp/initialize.json").read_text())
        out = proto.handle(init)
        self.assertEqual(out["id"], init["id"])
        self.assertEqual(out["result"]["serverInfo"], {"name": SERVER_NAME, "version": SERVER_VERSION})
        self.assertEqual(out["result"]["protocolVersion"], "2025-03-26")
        listed = proto.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual(len(listed["result"]["tools"]), len(tools))
        self.assertEqual(listed["result"]["tools"][0]["name"], "read_file")
        call = json.loads((FIX / "mcp/tools_call.json").read_text())
        out = proto.handle(call)
        self.assertEqual(calls[-1], ("bash", {"command": "echo hi"}))
        self.assertEqual(out["result"]["content"][0]["text"], "hi\n")
        done_expected = json.loads((FIX / "mcp/tools_call_done.json").read_text())
        self.assertEqual(out["id"], done_expected["id"]); self.assertFalse(out["result"]["isError"])
        # running fixture shape is exactly what the protocol result content carries
        running = json.loads((FIX / "mcp/tools_call_running.json").read_text())
        self.assertIn("STILL RUNNING", running["result"]["content"][0]["text"])
        # suppression fixture config remains parseable JSON
        suppression = json.loads((FIX / "mcp/suppression.json").read_text())
        self.assertIsInstance(suppression, (dict, list))
        # malformed request fixture
        self.assertIn("error", proto.handle({"id": 99, "method": "x"}))

    def test_config_error_quota_fixtures(self):
        for path in list((FIX / "config").glob("*.json")) + list((FIX / "errors").glob("*.json")) + list((FIX / "quota").rglob("*.json")):
            if path.name == "session_broken.json":
                continue
            json.loads(path.read_text())
        self.assertIn("quota", (FIX / "errors/quota_notice.txt").read_text().lower())
        for path in list((FIX / "errors").glob("agy_version_*.txt")):
            self.assertTrue(path.read_text().strip())
        self.assertGreater((FIX / "stream_json/overcap_prompt.txt").stat().st_size, 0)


if __name__ == "__main__": unittest.main()
