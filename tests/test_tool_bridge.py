from __future__ import annotations
import threading, time, unittest
from bridge_slices.turn import tool_bridge as tb
from bridge_slices.turn.roundtrip import ToolRoundTrips
from bridge_slices.turn.stream_adapter import StreamEmitter


class FakeStream:
    def __init__(self): self.events = []; self.result = None; self.ended = False
    def push(self, ev): self.events.append(ev)
    def end(self, result): self.result = result; self.ended = True


class ToolBridgeTest(unittest.TestCase):
    def test_emit_tool_use_and_finish(self):
        stream = FakeStream()
        emitter = StreamEmitter(stream, {"id": "m", "api": "agy-bridge"})
        tb.deliver_tool_use(emitter, "c1", "bash", {"command": "ls"})
        tb.finish_tool_use_stream(emitter)
        kinds = [e["type"] for e in stream.events]
        self.assertEqual(kinds, ["start", "toolcall_start", "toolcall_delta", "toolcall_end", "done"])
        done = [e for e in stream.events if e["type"] == "done"][0]
        self.assertEqual(done["message"]["stopReason"], "toolUse")
        self.assertEqual(done["message"]["content"][0]["name"], "bash")
        self.assertTrue(stream.ended)

    def test_resolve_trailing_tool_results_fast_and_escalated(self):
        rt = ToolRoundTrips(park_timeout_ms=5000)
        rt.park("c1", "bash", kind="bridge", args={"command": "ls"})
        resolved = tb.resolve_trailing_tool_results(rt, [
            {"role": "assistant", "content": "x"},
            {"role": "toolResult", "toolCallId": "c1", "content": [{"type": "text", "text": "out"}], "isError": False},
        ])
        self.assertEqual(resolved[0]["callId"], "c1"); self.assertTrue(resolved[0]["delivered"])
        self.assertEqual(rt.pending_ids, [])
        # escalated round trip
        rt.park("c2", "git", kind="bridge")
        rt.escalate("c2")
        resolved = tb.resolve_trailing_tool_results(rt, [
            {"role": "toolResult", "toolCallId": "c2", "content": "done!", "isError": False}])
        self.assertTrue(resolved[0]["escalated"]); self.assertTrue(resolved[0]["delivered"])
        polled = rt.poll("c2")
        self.assertEqual(polled.state, "done"); self.assertEqual(polled.result, "done!")

    def test_poll_request_still_running_handoff_and_errors(self):
        rt = ToolRoundTrips(park_timeout_ms=5000)
        rt.park("c1", "slow", kind="bridge")
        rt.escalate("c1")
        ans1 = tb.handle_poll_request(rt, "c1", handoff_after=3)
        self.assertIn("STILL RUNNING: c1", ans1["content"][0]["text"])
        ans2 = tb.handle_poll_request(rt, "c1", handoff_after=3)
        self.assertIn("poll 2", ans2["content"][0]["text"])
        ans3 = tb.handle_poll_request(rt, "c1", handoff_after=3)
        self.assertIn("STOP POLLING", ans3["content"][0]["text"])
        rt.settle_escalated("c1", "final")
        done = tb.handle_poll_request(rt, "c1")
        self.assertEqual(done["content"][0]["text"], "final"); self.assertFalse(done["isError"])
        self.assertTrue(rt.poll("c1").delivered)
        unknown = tb.handle_poll_request(rt, "missing")
        self.assertTrue(unknown["isError"])
        rt.park("c2", "bad", kind="bridge"); rt.escalate("c2"); rt.settle_escalated("c2", "oops", is_error=True)
        err = tb.handle_poll_request(rt, "c2")
        self.assertTrue(err["isError"]); self.assertIn("ERROR: oops", err["content"][0]["text"])
        self.assertEqual(tb.poll_catalog_def()["name"], "bridge_poll_result")

    def test_park_failure_and_late_delivery(self):
        rt = ToolRoundTrips(park_timeout_ms=5000)
        rt.park("c1", "bash", kind="bridge")
        rt.park("c2", "read", kind="bridge")
        rt.fail("c1", "turn died")
        prompt = tb.park_failure_prompt(rt, "c1", "continue")
        self.assertIn('pi tool "bash": turn died.', prompt)
        self.assertTrue(prompt.endswith("continue"))
        self.assertIsNone(tb.park_failure_prompt(rt, "c1"))
        # late deliver of escalated result
        rt.escalate("c2"); rt.settle_escalated("c2", "late data")
        late = tb.deliver_late_results(rt, "next")
        self.assertIn('pi tool "read"', late); self.assertIn("late data", late)
        self.assertIsNone(tb.deliver_late_results(rt))
        # a trailing toolResult can also resolve oldest pending without id
        rt.park("anon", "bash", kind="bridge")
        res = tb.resolve_trailing_tool_results(rt, [{"role": "toolResult", "content": "ok"}])
        self.assertEqual(res[0]["callId"], "anon")


if __name__ == "__main__":
    unittest.main()
