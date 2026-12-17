from __future__ import annotations
import tempfile, unittest
from pathlib import Path
from bridge_slices.session.store import SessionStore
from bridge_slices.turn import recovery as r
from bridge_slices.turn.roundtrip import ToolRoundTrips


class RecoveryTest(unittest.TestCase):
    def test_resume_and_compaction_prompt_selection(self):
        self.assertEqual(r.choose_turn_prompt([{"role": "user", "content": [{"type": "text", "text": "hi"}]}], bound=False),
                         {"prompt": "hi", "source": "user"})
        self.assertEqual(r.choose_turn_prompt([{"role": "toolResult", "content": "x"}], bound=True)["prompt"], r.RESUME_PROMPT)
        self.assertEqual(r.choose_turn_prompt([{"role": "assistant", "content": "x"}], bound=True, compaction_handoff=True),
                         {"prompt": r.COMPACTION_RESUME_PROMPT, "source": "compaction-resume"})
        self.assertEqual(r.choose_turn_prompt([{"role": "assistant", "content": "x"}], bound=False)["source"], "none")
        self.assertEqual(r.choose_turn_prompt([], bound=False)["error"], "No user message to send to agy.")

    def test_compaction_detection_and_fingerprint(self):
        msgs = [{"role": "user", "content": "normal"},
                {"role": "user", "content": f"{r.COMPACTION_MARKER}... <summary> hello </summary>"},
                {"role": "assistant", "content": "ok"}]
        self.assertEqual(r.find_last_compaction_idx(msgs), 1)
        self.assertEqual(r.find_last_compaction_idx([{"role": "assistant", "content": "x"}]), -1)
        a = r.compaction_fingerprint(msgs[1])
        b = r.compaction_fingerprint({"role": "user", "content": f"{r.COMPACTION_MARKER}... <summary> hello </summary>"})
        self.assertEqual(a, b)
        self.assertEqual(a.split(":")[0], str(len(r.strip_compaction_wrapping(r.blocks_to_text(msgs[1]["content"])))))

    def test_late_result_and_steer_text(self):
        prompt = r.build_late_result_prompt([
            {"name": "bash", "reason": "turn died", "text": "  out  "},
            {"name": "read", "reason": "timeout", "text": "", "isError": True},
        ], "next?")
        self.assertIn('pi tool "bash": turn died.\nResult:\nout', prompt)
        self.assertIn('pi tool "read": timeout.\nThe tool reported an error:\n(no output)', prompt)
        self.assertTrue(prompt.endswith("\n\nnext?"))
        self.assertIn("supersedes the current plan", r.build_steer_carry_text("hi"))
        self.assertIn("image", r.build_steer_carry_text(""))
        self.assertTrue(r.terminator_tool_result_tail([{"role": "toolResult"}]))

    def test_cleanup_dead_binding_and_late_reroute(self):
        with tempfile.TemporaryDirectory() as td:
            store = SessionStore(Path(td) / "s.json")
            store.set("k", {"conversationId": "dead"})
            rt = ToolRoundTrips(park_timeout_ms=5000)
            rt.park("plain", "bash", kind="bridge")
            rt.park("esc", "git", kind="bridge")
            rt.escalate("esc")
            rt.settle_escalated("esc", "committed")
            summary = r.cleanup_dead_binding(store, "k", rt, "dead binding")
            self.assertTrue(summary["hadBinding"])
            self.assertEqual(summary["conversationId"], "dead")
            self.assertEqual(summary["failed"], 1)
            self.assertIsNone(store.get("k"))
            self.assertEqual(rt.dead_ids, ["plain"])
            rerouted = r.reroute_late_results(rt, "user msg")
            self.assertIn('pi tool "git"', rerouted)
            self.assertIn("committed", rerouted)
            self.assertTrue(rerouted.endswith("user msg"))
            self.assertIsNone(r.reroute_late_results(rt))


if __name__ == "__main__":
    unittest.main()
