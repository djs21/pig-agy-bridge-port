from __future__ import annotations
import json, threading, unittest, urllib.request
from types import SimpleNamespace
from pabp_slices.agent.provider import start_bridge_mcp
from pabp_slices.mcp.protocol import text_content
from pabp_slices.tools.wrapper import register_antigravity_wrapper
from pabp_slices.turn import tool_bridge as tb
from pabp_slices.turn.native_tools import WrapperReplay, map_agy_tool_to_native
from pabp_slices.turn.roundtrip import ToolRoundTrips
from pabp_slices.turn.stream_adapter import StreamEmitter
from pabp_slices.turn.turn_channel import TurnChannel
from tests.helpers import FakeCtx, FakeExt

MODEL = {"id": "m", "api": "agy-bridge", "provider": "antigravity"}


class FakeStream:
    def __init__(self): self.events = []; self.result = None; self.ended = False
    def push(self, ev): self.events.append(ev)
    def end(self, result): self.result = result; self.ended = True


class NativeToolMapTest(unittest.TestCase):
    def test_read_only_mappings_and_rejections(self):
        self.assertEqual(map_agy_tool_to_native("read_file", {"Path": "/a", "StartLine": 2, "EndLine": 4}),
                         {"tool": "read", "args": {"path": "/a", "offset": 2, "limit": 3}})
        self.assertEqual(map_agy_tool_to_native("view_file", {"file_path": "/b"}),
                         {"tool": "read", "args": {"path": "/b"}})
        self.assertEqual(map_agy_tool_to_native("list_dir", {"DirectoryPath": "/d"}),
                         {"tool": "ls", "args": {"path": "/d"}})
        self.assertEqual(map_agy_tool_to_native("grep_search", {"Query": "x", "SearchPath": "/d"}),
                         {"tool": "grep", "args": {"pattern": "x", "path": "/d"}})
        self.assertEqual(map_agy_tool_to_native("find_by_name", {"pattern": "*.py"}),
                         {"tool": "find", "args": {"pattern": "*.py"}})
        self.assertIsNone(map_agy_tool_to_native("run_command", {"CommandLine": "git status"}))
        self.assertIsNone(map_agy_tool_to_native("read_file", {"Path": "/a", "CommandLine": "x"}))
        self.assertIsNone(map_agy_tool_to_native("read_file", {"Path": "/a", "EndLine": 3}))
        self.assertIsNone(map_agy_tool_to_native("view_file", {"StartLine": 9, "EndLine": 2, "Path": "/a"}))
        self.assertIsNone(map_agy_tool_to_native("view_file", {"StartLine": 0, "Path": "/a"}))
        self.assertIsNone(map_agy_tool_to_native("exec_command", {"Path": "/a"}))
        self.assertIsNone(map_agy_tool_to_native("view_file", {"Path": "/a", "extra": None}))


class StreamToolReplayTest(unittest.TestCase):
    def test_tool_start_and_run_command_never_emit_raw_toolcall(self):
        stream = FakeStream()
        emitter = StreamEmitter(stream, MODEL)
        emitter.activity({"kind": "tool_start", "toolCallId": "c1", "name": "run_command",
                          "args": {"CommandLine": "git status"}})
        self.assertEqual(stream.events, [])
        emitter.activity({"kind": "tool_done", "toolCallId": "c1", "output": "ignored"})
        kinds = [e["type"] for e in stream.events]
        self.assertNotIn("toolcall_start", kinds)
        self.assertFalse(emitter.terminal)
        emitter.finish(error="stop")
        # no toolCall named run_command anywhere
        names = [b.get("name") for b in emitter.message["content"] if b.get("type") == "toolCall"]
        self.assertNotIn("run_command", names)

    def test_replay_disabled_shows_thinking_label_only(self):
        stream = FakeStream()
        emitter = StreamEmitter(stream, MODEL)
        emitter.activity({"kind": "tool_done", "toolCallId": "c1", "name": "run_command",
                          "args": {"CommandLine": "git status"}, "output": "old"})
        emitter.finish(stop_reason="stop")
        kinds = [e["type"] for e in stream.events]
        self.assertNotIn("toolcall_start", kinds)
        thinking = "".join(e.get("delta", "") for e in stream.events if e["type"] == "thinking_delta")
        self.assertIn("[agy tool: run_command]", thinking)

    def test_run_command_wrapped_and_replayed_not_reexecuted(self):
        replay = WrapperReplay(); rt = ToolRoundTrips(park_timeout_ms=5000)
        stream = FakeStream(); logs = []
        emitter = StreamEmitter(stream, MODEL, replay=replay, round_trips=rt,
                                native_active=lambda name: name in {"antigravity", "read", "bash"},
                                log=lambda *a: logs.append(a))
        emitter.activity({"kind": "tool_start", "toolCallId": "c1", "name": "run_command",
                          "args": {"CommandLine": "git status"}})
        result = emitter.activity({"kind": "tool_done", "toolCallId": "c1", "output": "old output"})
        self.assertEqual(result, "parked")
        done = [e for e in stream.events if e["type"] == "done"][0]
        self.assertEqual(done["reason"], "toolUse")
        calls = [b for b in done["message"]["content"] if b["type"] == "toolCall"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "antigravity")
        self.assertNotEqual(calls[0]["name"], "run_command")
        key = calls[0]["arguments"]["key"]
        self.assertEqual(calls[0]["arguments"]["tool"], "run_command")
        self.assertEqual(replay.take(key), "old output")
        self.assertIn(calls[0]["id"], rt.pending_ids)
        tb.resolve_trailing_tool_results(rt, [{"role": "toolResult", "toolCallId": calls[0]["id"],
                                               "content": "ignored"}])
        self.assertNotIn(calls[0]["id"], rt.pending_ids)
        self.assertEqual(logs, [])

    def test_wrapper_inactive_and_mcp_tool_skipped(self):
        replay = WrapperReplay(); rt = ToolRoundTrips(park_timeout_ms=5000)
        stream = FakeStream()
        emitter = StreamEmitter(stream, MODEL, replay=replay, round_trips=rt,
                                native_active=lambda name: name in {"read"})
        emitter.activity({"kind": "tool_done", "name": "run_command", "args": {"CommandLine": "ls"}, "output": "x"})
        emitter.activity({"kind": "tool_done", "name": "call_mcp_tool", "args": {"ToolName": "bash"}, "output": "x"})
        self.assertNotIn("toolcall_start", [e["type"] for e in stream.events])
        self.assertEqual(replay.size, 0)
        self.assertEqual(rt.pending_ids, [])

    def test_read_only_maps_to_real_pi_tool_and_tracks(self):
        replay = WrapperReplay(); rt = ToolRoundTrips(park_timeout_ms=5000)
        stream = FakeStream()
        emitter = StreamEmitter(stream, MODEL, replay=replay, round_trips=rt,
                                native_active=lambda name: name in {"read", "antigravity"})
        emitter.activity({"kind": "tool_start", "toolCallId": "c1", "name": "read_file",
                          "args": {"Path": "/workspace/a.py", "StartLine": 2, "EndLine": 3}})
        self.assertEqual(emitter.activity({"kind": "tool_done", "toolCallId": "c1", "output": "text"}), "parked")
        call = [b for b in emitter.message["content"] if b["type"] == "toolCall"][0]
        self.assertEqual(call["name"], "read")
        self.assertEqual(call["arguments"]["path"], "/workspace/a.py")
        self.assertEqual(call["arguments"]["offset"], 2)
        self.assertEqual(call["arguments"]["limit"], 2)
        self.assertEqual(replay.size, 0)
        self.assertIn(call["id"], rt.pending_ids)

    def test_bridge_call_emits_real_tool_and_parks_until_result(self):
        rt = ToolRoundTrips(park_timeout_ms=5000)
        stream = FakeStream()
        emitter = StreamEmitter(stream, MODEL, replay=WrapperReplay(), round_trips=rt,
                                native_active=lambda name: name in {"bash", "antigravity"})
        self.assertEqual(emitter.activity({"kind": "bridge_call", "callId": "b1", "name": "bash",
                                           "args": {"command": "ls"}}), "parked")
        done = [e for e in stream.events if e["type"] == "done"][0]
        call = [b for b in done["message"]["content"] if b["type"] == "toolCall"][0]
        self.assertEqual(call["name"], "bash"); self.assertEqual(call["arguments"], {"command": "ls"})
        self.assertIn("b1", rt.pending_ids)
        entry = rt.get("b1")
        resolved = tb.resolve_trailing_tool_results(rt, [{"role": "toolResult", "toolCallId": "b1",
                                                          "content": [{"type": "text", "text": "ok"}]}])
        self.assertTrue(resolved[0]["delivered"])
        self.assertEqual(entry.future.result(timeout=1), "ok")
        self.assertEqual(rt.pending_ids, [])

    def test_wrapper_tool_registration_and_single_use_replay(self):
        replay = WrapperReplay(); replay.set("wrap-1", "recorded")
        rt = SimpleNamespace(replay=replay)
        ext = FakeExt()
        reg = register_antigravity_wrapper(ext, rt)
        self.assertEqual(reg["name"], "antigravity")
        self.assertEqual([t["name"] for t in ext.tools], ["antigravity"])
        handler = ext.tools[0]["handler"]
        out = handler(object(), {"tool": "run_command", "key": "wrap-1"})
        self.assertEqual(out["content"][0]["text"], "recorded")
        self.assertTrue(out["details"]["replay"])
        missing = handler(object(), {"tool": "run_command", "key": "wrap-1"})
        self.assertIn("no recorded output", missing["content"][0]["text"])


class McpParkingTest(unittest.TestCase):
    def test_bridge_call_waits_for_pi_tool_result(self):
        rt = SimpleNamespace(round_trips=ToolRoundTrips(park_timeout_ms=5000),
                             active_channels=[TurnChannel()], server_handle=None)
        handle = None
        try:
            handle = start_bridge_mcp(None, rt, FakeCtx())
            out = {}
            def request():
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": "bash", "arguments": {"command": "ls"}}})
                req = urllib.request.Request(handle.url, data=body.encode(),
                                             headers={"Content-Type": "application/json",
                                                      "x-bridge-token": handle.token}, method="POST")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    out["body"] = json.loads(resp.read())
            thread = threading.Thread(target=request, daemon=True)
            thread.start()
            channel = rt.active_channels[0]
            activity = None
            for _ in range(100):
                items = channel.take(None, timeout=0.02)
                if items:
                    activity = items[0]; break
            self.assertIsNotNone(activity)
            self.assertEqual(activity["kind"], "bridge_call")
            self.assertEqual(activity["name"], "bash")
            rt.round_trips.unpark(activity["callId"], "from pi", is_error=False)
            thread.join(5)
            self.assertFalse(thread.is_alive())
            body = out["body"]
            self.assertFalse(body["result"]["isError"])
            self.assertEqual(body["result"]["content"][0]["text"], "from pi")
        finally:
            if handle is not None:
                handle.stop()


if __name__ == "__main__": unittest.main()
