from __future__ import annotations
import os, tempfile, threading, time, unittest
from pathlib import Path
from bridge_slices.turn import parked_turn
from bridge_slices.turn.compaction_preempt import preempt_parked_turn_for_compaction, turn_blocked_on_pi
from bridge_slices.turn.roundtrip import ToolRoundTrips


class ParkedTurnTest(unittest.TestCase):
    def test_extract_parked_answer_rules(self):
        t0 = 1_700_000_000_000
        iso = lambda ms: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ms / 1000)) + "Z"
        tail = "\n".join([
            '{bad json',
            '{"source":"MODEL","type":"TOOL","status":"DONE","created_at":"' + iso(t0 - 5000) + '","content":"old"}',
            '{"source":"MODEL","type":"PLANNER_RESPONSE","status":"DONE","created_at":"' + iso(t0 + 1000) + '","content":"final answer"}',
        ])
        self.assertEqual(parked_turn.extract_parked_answer(tail, t0), "final answer")
        # tool_calls makes newest response non-final
        no = '{"source":"MODEL","type":"PLANNER_RESPONSE","status":"DONE","created_at":"' + iso(t0 + 100) + '","content":"x","tool_calls":[{}]}'
        self.assertIsNone(parked_turn.extract_parked_answer(tail + "\n" + no, t0))
        # non-MODEL newer step means no parked answer
        other = '{"source":"USER","type":"PLANNER_RESPONSE","status":"DONE","created_at":"' + iso(t0 + 100) + '","content":"x"}'
        self.assertIsNone(parked_turn.extract_parked_answer(tail + "\n" + other, t0))
        # steps older than turn break scan
        old = '{"source":"MODEL","type":"PLANNER_RESPONSE","status":"DONE","created_at":"' + iso(t0 - 10000) + '","content":"old"}'
        self.assertIsNone(parked_turn.extract_parked_answer(tail + "\n" + old, t0))
        self.assertIsNone(parked_turn.extract_parked_answer("", t0))
        self.assertEqual(parked_turn.extract_parked_answer('{"source":"MODEL","type":"PLANNER_RESPONSE","status":"DONE","created_at":"' + iso(t0 + 1) + '","content":""}', t0), None)

    def test_read_tail_bounded_and_missing(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t.jsonl"
            p.write_text("a" * 1000 + "END")
            self.assertEqual(parked_turn.read_transcript_tail(p, 3), "END")
            self.assertEqual(parked_turn.read_transcript_tail(Path(td) / "missing"), "")
            self.assertIsNone(parked_turn.parked_turn_answer("none", 0, home=td))


class PreemptTest(unittest.TestCase):
    def test_turn_blocked_and_preempt(self):
        rt = ToolRoundTrips(park_timeout_ms=5000)
        rt.park("a", "tool", kind="bridge")
        self.assertTrue(turn_blocked_on_pi(rt))
        rt.escalate("a")
        # escalated calls have a poll handle and do not block pi compaction
        self.assertFalse(turn_blocked_on_pi(rt))
        rt.settle_escalated("a", "done")
        rt.park("b", "tool2", kind="bridge")

        class Driver:
            active_handle = object()
            def __init__(self): self.closed = 0
            def close(self): self.closed += 1

        d = Driver()
        logs = []
        self.assertTrue(preempt_parked_turn_for_compaction(d, rt, log=lambda *a: logs.append(a)))
        self.assertEqual(d.closed, 1)
        d.active_handle = None
        self.assertFalse(preempt_parked_turn_for_compaction(d, rt))

    def test_preempt_timeout_bounded(self):
        rt = ToolRoundTrips(park_timeout_ms=5000)
        rt.park("a", "tool", kind="bridge")
        gate = threading.Event()
        class Stuck:
            active_handle = object()
            def close(self): gate.wait(1)
        logs = []
        start = time.time()
        self.assertTrue(preempt_parked_turn_for_compaction(Stuck(), rt, close_timeout_ms=50,
                                                           log=lambda *a: logs.append(a)))
        self.assertLess(time.time() - start, 0.5)
        self.assertTrue(any("compaction-preempt-close-timeout" in str(x) for x in logs))
        gate.set()


if __name__ == "__main__":
    unittest.main()
