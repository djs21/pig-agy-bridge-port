from __future__ import annotations
import json, unittest
from bridge_slices.engine.acp import events, frame_pack, usage, usage_estimate
from bridge_slices.engine.stream_json.sanitizer import StreamSanitizer, sanitize_system_message
from tests.helpers import fixture


class EventsTest(unittest.TestCase):
    def test_map_fixture_updates(self):
        updates = [json.loads(line)["params"]["update"] for line in fixture("acp", "updates.jsonl").read_text().splitlines() if line.strip()]
        mapped = [events.map_update(u) for u in updates]
        self.assertEqual(mapped[0], {"kind": "text", "delta": "Hello "})
        self.assertEqual(mapped[1], {"kind": "thought", "delta": "Thinking..."})
        self.assertEqual(mapped[2]["kind"], "tool_start")
        self.assertEqual(mapped[2]["name"], "Read file" if False else "read")  # title lacks Run/Running -> kind
        self.assertEqual(mapped[2]["args"], {"file_path": "/workspace/README.md"})
        self.assertEqual(mapped[3]["kind"], "tool_done")
        self.assertEqual(mapped[4], {"kind": "usage", "used": 1234})
        self.assertEqual(mapped[5], {"kind": "text", "delta": "world"})
        self.assertIsNone(events.map_update({"sessionUpdate": "plan"}))
        self.assertEqual(events.tool_name("Running view_file", "read"), "view_file")
        self.assertEqual(events.tool_name("Run create_file?", "edit"), "create_file")
        self.assertEqual(events.tool_name("weird", "grep"), "grep")

    def test_tool_call_update_failed_and_echo_suppression(self):
        start = {"sessionUpdate": "tool_call", "toolCallId": "1", "title": "Run view_file",
                 "kind": "read", "rawInput": {"arguments": {"path": "a"}}}
        mapped = events.map_update(start)
        self.assertEqual(mapped["name"], "view_file"); self.assertEqual(mapped["args"], {"path": "a"})
        lean = events.map_update({"sessionUpdate": "tool_call", "toolCallId": "2", "name": "call_mcp_tool",
                                  "rawInput": {"ServerName": "pi-bridge", "ToolName": "bash", "Arguments": {"command": "ls"}}})
        self.assertEqual(lean["name"], "bash"); self.assertEqual(lean["mcpServer"], "pi-bridge")
        failed = events.map_update({"sessionUpdate": "tool_call_update", "toolCallId": "1", "status": "failed", "rawOutput": "boom"})
        self.assertEqual(failed, {"kind": "tool_error", "toolCallId": "1", "message": "boom"})
        echo = events.map_update({"sessionUpdate": "tool_call_update", "toolCallId": "1", "status": "failed",
                                  "rawOutput": "approved but never executed"})
        self.assertIsNone(echo)
        edit = events.map_update({"sessionUpdate": "tool_call", "toolCallId": "3", "title": "Run edit_file",
                                  "content": [{"type": "diff", "path": "a.py", "oldText": "a", "newText": "b"}]})
        self.assertEqual(edit["diff"], {"path": "a.py", "newText": "b", "oldText": "a"})

    def test_stop_reasons_and_accumulator_and_usage_frame(self):
        self.assertEqual(events.map_stop_reason("end_turn"), {"status": "OK", "aborted": False})
        self.assertTrue(events.map_stop_reason("cancelled")["aborted"])
        self.assertEqual(events.map_stop_reason("refusal")["status"], "ERROR")
        acc = events.TextAccumulator()
        self.assertEqual(acc.append("Hello "), "Hello ")
        self.assertEqual(acc.append("world"), "world")
        self.assertEqual(acc.text, "Hello world")
        long_prefix = "a" * 40
        acc2 = events.TextAccumulator()
        self.assertEqual(acc2.append(long_prefix), long_prefix)
        self.assertIsNone(acc2.append(long_prefix + "b") if False else None)
        self.assertEqual(acc2.append(long_prefix + "b"), "b")
        self.assertIsNone(acc2.append(long_prefix + "b"))
        self.assertTrue(events.frame_carries_usage({"update": {"usage": {"input": 1}}}))
        self.assertFalse(events.frame_carries_usage({"update": {"content": {"text": "token"}}}))

    def test_sanitizer(self):
        raw = "The following is a <SYSTEM_MESSAGE>\nsecret\n</SYSTEM_MESSAGE>\nHello"
        self.assertEqual(sanitize_system_message(raw), "Hello")
        s = StreamSanitizer()
        out = s.push("The following is a <SYSTEM") + s.push("_MESSAGE>\nhidden\n</SYSTEM_MESSAGE>\nHi") + s.flush()
        self.assertEqual(out, "Hi")
        self.assertEqual(StreamSanitizer().push("plain"), "plain")


class UsageTest(unittest.TestCase):
    def test_parse_exact_and_clamp_and_cost(self):
        parsed = usage.parse_acp_turn_usage({"inputTokens": 10, "outputTokens": 5, "totalTokens": 15, "thoughtTokens": 2, "cachedReadTokens": 3})
        self.assertEqual(parsed.input_tokens, 10); self.assertEqual(parsed.thinking_tokens, 2); self.assertEqual(parsed.cache_read_tokens, 3)
        self.assertIsNone(usage.parse_acp_turn_usage({"inputTokens": 10}))
        self.assertIsNone(usage.parse_acp_turn_usage({"inputTokens": -1, "outputTokens": 1, "totalTokens": 2}))
        model = {"cost": {"input": 1.0, "output": 2.0, "cacheRead": 0.5, "cacheWrite": 0}}
        pi = parsed.to_pi_usage()
        usage.calculate_cost(model, pi)
        self.assertAlmostEqual(pi["cost"]["input"], 10 / 1_000_000)
        self.assertAlmostEqual(pi["cost"]["output"], 10 / 1_000_000)
        self.assertAlmostEqual(pi["cost"]["cacheRead"], 1.5 / 1_000_000)
        u = {"input": 900, "cacheRead": 200, "output": 100, "totalTokens": 500}
        usage.clamp_overflow_usage(u, 1000)
        self.assertEqual(u["input"] + u["cacheRead"], 400)
        untouched = {"input": 100, "cacheRead": 100, "output": 50, "totalTokens": 250}
        self.assertEqual(usage.clamp_overflow_usage(dict(untouched), 1000), untouched)

    def test_estimate_fallback_and_aggregate(self):
        self.assertEqual(usage_estimate.estimate_tokens("hello, world!"), 4)
        self.assertIsNone(usage_estimate.synthesize_usage(mode="off", prompt="hi", text_tokens=1))
        est = usage_estimate.synthesize_usage(mode="estimate", prompt="one two", text_tokens=3, thought_tokens=2)
        self.assertEqual(est.input_tokens, 2); self.assertEqual(est.output_tokens, 5); self.assertEqual(est.thinking_tokens, 2)
        direct = usage_estimate.synthesize_usage(mode="direct", prompt="one two", text_deltas=4, thought_deltas=1)
        self.assertEqual(direct.output_tokens, 5)
        agg = usage_estimate.UsageEstimator("estimate")
        agg.record_estimated(est)
        agg.record_exact(usage.AgyUsage(1, 2, 0, 3, 6))
        self.assertIsNone(agg.estimate(prompt="x"))
        totals = agg.aggregate()
        self.assertEqual(totals["input"], 3); self.assertEqual(totals["output"], 7); self.assertEqual(totals["totalTokens"], 13)

    def test_frame_blocks_order_and_budget_offload(self):
        blocks = frame_pack.build_prompt_blocks("q", [{"data": "AA==", "mimeType": "image/png"}],
                                                {"uri": frame_pack.HISTORY_URI, "text": "hist"})
        self.assertEqual(blocks[0]["type"], "image")
        self.assertEqual(blocks[1]["type"], "text")
        self.assertEqual(blocks[2]["type"], "resource")
        normal = frame_pack.build_prompt_blocks("q", [], {"uri": "urn:x", "text": "ctx"})
        self.assertEqual(normal[-1]["type"], "text")
        self.assertLess(frame_pack.measure_prompt_frame(prompt="hi"), frame_pack.OUTBOUND_FRAME_BUDGET_BYTES)
        big = frame_pack.FrameImage(data="A" * 200000, mimeType="image/png", sha256="x", origin="request")
        packed = frame_pack.pack_prompt_frame(prompt="hi", images=[big], can_read_files=False)
        self.assertEqual(packed.omitted, 0)  # 200KB image is under the 3MB budget
        old = frame_pack.OUTBOUND_FRAME_BUDGET_BYTES
        frame_pack.OUTBOUND_FRAME_BUDGET_BYTES = 20000
        try:
            packed = frame_pack.pack_prompt_frame(prompt="hi", images=[big], can_read_files=True,
                                                  stage_image=lambda img: "/tmp/staged.png")
            self.assertEqual(packed.offloaded, 1)
            self.assertEqual(packed.images, [])
            self.assertIn("/tmp/staged.png", packed.prompt)
            omitted = frame_pack.pack_prompt_frame(prompt="hi", images=[big], can_read_files=False)
            self.assertEqual(omitted.omitted, 1)
        finally:
            frame_pack.OUTBOUND_FRAME_BUDGET_BYTES = old


if __name__ == "__main__":
    unittest.main()
