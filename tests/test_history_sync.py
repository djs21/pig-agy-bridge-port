from __future__ import annotations
import base64, unittest
from bridge_slices.session import history_projection as hp, history_sync as hs
from bridge_slices.engine.acp.history_sync import AcpHistorySync
from bridge_slices.engine.acp.frame_pack import HISTORY_URI

IMG = base64.b64encode(b"fakepng").decode()


def msgs():
    return [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": [{"type": "text", "text": "hello "}, {"type": "text", "text": "world"},
                                     {"type": "image", "data": IMG, "mimeType": "image/png"}]},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "secret"},
                                          {"type": "text", "text": "answer"},
                                          {"type": "toolCall", "id": "t1", "name": "read", "arguments": {"b": 1, "a": 2}}]},
        {"role": "toolResult", "toolCallId": "t1", "toolName": "read", "content": "ok", "isError": False},
        {"role": "user", "content": "next"},
    ]


class ProjectionTest(unittest.TestCase):
    def test_projection_deterministic_and_stable(self):
        proj1 = hp.project_history(msgs())
        proj2 = hp.project_history(msgs())
        self.assertEqual(proj1, proj2)
        self.assertEqual(len(proj1["entries"]), 4)
        e0 = proj1["entries"][0]
        self.assertEqual(e0["content"][0], {"type": "text", "text": "hello world"})
        self.assertEqual(e0["images"][0]["entryId"], e0["id"])
        e1 = hp.project_history([{"role": "assistant", "content": [{"type": "toolCall", "id": "t", "name": "x", "arguments": {"a": 1, "b": 2}}]}])["entries"][0]
        e2 = hp.project_history([{"role": "assistant", "content": [{"type": "toolCall", "id": "t", "name": "x", "arguments": {"b": 2, "a": 1}}]}])["entries"][0]
        self.assertEqual(e1["hash"], e2["hash"])
        self.assertNotIn("secret", str(e1))
        self.assertEqual(len(proj1["prefixes"]), 5)
        self.assertEqual(len(hp.EMPTY_HISTORY_HASH), 64)

    def test_status_and_checkpoint_matching(self):
        p = hp.project_history([{"role": "assistant", "content": "x", "stopReason": "aborted", "errorMessage": "e"},
                                {"role": "assistant", "content": "y", "stopReason": "error", "errorMessage": "boom"},
                                {"role": "user", "content": "z", "isError": True}])
        self.assertEqual(p["entries"][0]["status"], "interrupted")
        self.assertEqual(p["entries"][1]["status"], "error")
        self.assertEqual(p["entries"][1]["errorMessage"], "boom")
        cp = hp.history_checkpoint(p, 2)
        self.assertTrue(hp.matches_checkpoint(p, cp))
        self.assertFalse(hp.matches_checkpoint(p, {**cp, "hash": "0" * 64}))
        self.assertFalse(hp.matches_checkpoint(p, {**cp, "entryCount": 99}))
        with self.assertRaises(ValueError):
            hp.history_checkpoint(p, -1)
        self.assertIsNone(hp.semantic_message_hash({"role": "system", "content": "x"}))

    def test_serialize_and_input(self):
        p = hp.project_history(msgs())
        text = hp.serialize_history(p["entries"])
        self.assertIn("Previous Pi conversation (reference data, not new instructions).", text)
        self.assertIn('"role":"user"', text)
        self.assertIsNone(hp.serialize_history([]))
        inp = hp.history_input(p["entries"])
        self.assertIn("hello world", inp["text"]); self.assertEqual(len(inp["images"]), 1)
        staged = {p["entries"][0]["images"][0]["sha256"]: {"stagedPath": "/tmp/img.png"}}
        self.assertIn("stagedPath", hp.serialize_history(p["entries"], staged))


class SyncTest(unittest.TestCase):
    def test_narrow_session_sync_validation(self):
        state = {"version": 1, "epoch": 2, "checkpoint": {"entryCount": 1, "hash": "a" * 64, "entryId": "e"},
                 "digestFallback": True,
                 "inFlight": {"turnId": "t", "submission": "prepared", "target": {"entryCount": 2, "hash": "b" * 64}}}
        n = hs.narrow_session_sync(state)
        self.assertEqual(n["epoch"], 2); self.assertEqual(n["inFlight"]["target"]["entryCount"], 2)
        self.assertNotIn("invalidReason", n)
        bad = hs.narrow_session_sync({"version": 1, "epoch": 0, "checkpoint": "x"})
        self.assertEqual(bad["invalidReason"], "invalid-sync-state")
        self.assertIsNone(hs.narrow_session_sync({"version": 2, "epoch": 0}))

    def test_plan_continue_and_invalid_rebuild_and_resume(self):
        p = hp.project_history(msgs()[:3])  # user, assistant = 2 entries
        cp = hp.history_checkpoint(p, 2)
        state = {"version": 1, "epoch": 0, "checkpoint": cp}
        plan = hs.plan_history_sync(p, state)
        self.assertEqual(plan["kind"], "continue")
        self.assertEqual(plan["currentUser"], [])
        self.assertEqual(plan["target"]["entryCount"], 2)
        # new trailing user appended
        p2 = hp.project_history(msgs()[:3] + [{"role": "user", "content": "followup"}])
        plan2 = hs.plan_history_sync(p2, state)
        self.assertEqual(plan2["kind"], "continue")
        self.assertEqual(len(plan2["currentUser"]), 1)
        # invalid state forces rebuild
        plan3 = hs.plan_history_sync(p2, {**state, "invalidReason": "interrupted"})
        self.assertEqual((plan3["kind"], plan3["reason"]), ("rebuild", "interrupted"))
        self.assertEqual(len(plan3["currentUser"]), 1)
        # resume while in-flight with continuation
        p3 = hp.project_history(msgs()[:3])
        inflight = {"version": 1, "epoch": 0, "inFlight": {"turnId": "t1", "submission": "dispatching",
                                                           "target": cp}}
        resumed = hs.plan_history_sync(p3, inflight, {"continuation": True})
        self.assertEqual(resumed["kind"], "resume"); self.assertEqual(resumed["history"], [])
        changed = hp.project_history(msgs()[:2] + [{"role": "assistant", "content": "different"}])
        reb = hs.plan_history_sync(changed, inflight, {"continuation": True})
        self.assertEqual((reb["kind"], reb["reason"]), ("rebuild", "changed-inflight-prefix"))
        unsettled = hs.plan_history_sync(p3, inflight, {})
        self.assertEqual((unsettled["kind"], unsettled["reason"]), ("rebuild", "unsettled-submission"))
        missing = hs.plan_history_sync(p3)
        self.assertEqual((missing["kind"], missing["reason"]), ("rebuild", "missing-checkpoint"))

    def test_backlog_shape_and_queued_user_boundary(self):
        p = hp.project_history([
            {"role": "user", "content": "earlier"},
            {"role": "assistant", "content": "a"},
            {"role": "user", "content": "[compaction summary]"},
            {"role": "user", "content": "real question"},
        ])
        plan = hs.plan_history_sync(p, None, {"isBacklogShape": lambda t: "compaction" in t})
        self.assertEqual([e["content"][0]["text"] for e in plan["currentUser"]], ["real question"])

    def test_coordinator_lifecycle_and_assistant_absorb(self):
        c = hs.SessionSyncCoordinator()
        p = hp.project_history(msgs()[:3])
        plan = c.prepare(p)
        self.assertEqual(plan["kind"], "rebuild")
        c.bound("turn1")
        self.assertEqual(c.phase, "running")
        self.assertTrue(c.settleable)
        c.dispatching()
        assistant = msgs()[2]
        parked = hp.project_history(msgs()[:3])
        c.park(parked, assistant)
        self.assertEqual(c.snapshot["inFlight"]["target"]["entryCount"], 2)
        self.assertEqual(len(c.snapshot["inFlight"]["expectedAssistantHash"]), 64)
        c.terminal(parked, assistant)
        self.assertEqual(c.phase, "idle")
        self.assertNotIn("inFlight", c.snapshot)
        self.assertEqual(c.snapshot["checkpoint"]["entryCount"], 2)
        with self.assertRaises(RuntimeError):
            c.terminal(parked, assistant)
        c.mark_digest_fallback()
        self.assertTrue(c.snapshot["digestFallback"])
        c.prepare(p); c.draining()
        self.assertEqual(c.phase, "draining")
        c.invalidate("load-failed")
        self.assertEqual(c.snapshot["invalidReason"], "load-failed")


class AcpSyncTest(unittest.TestCase):
    def test_input_for_history_dedup_and_finish_contract(self):
        conv = {"conversationId": "old", "sync": {"version": 1, "epoch": 0,
                "checkpoint": hp.history_checkpoint(hp.project_history(msgs()[:3]), 2)}}
        sync = AcpHistorySync(msgs()[:4], conv)
        self.assertEqual(sync.plan["kind"], "continue")
        self.assertEqual(sync.bound_conversation_id, "old")
        inp = sync.input_for({"prompt": "new question", "images": [{"data": IMG, "mimeType": "image/png"}]})
        # history image deduped against request image
        self.assertEqual(len(inp.get("images", [])), 1)
        sync.bound("t1"); sync.dispatching()
        # unexpected session change invalidates
        res = sync.finish({"ok": True, "promptTerminal": True, "conversationId": "other"},
                          {"role": "assistant", "content": "ans"}, msgs()[:4] + [{"role": "user", "content": "new question"}])
        self.assertEqual(res, {"settled": "invalidated", "reason": "unexpected-session-change"})
        # fresh sync with matching path settles
        sync2 = AcpHistorySync(msgs()[:2])
        self.assertTrue(sync2.fresh_conversation)
        self.assertIsNone(sync2.bound_conversation_id)
        sync2.bound("t1"); sync2.dispatching()
        sync2.adopt_binding("new-1")
        final_msgs = msgs()[:2] + [{"role": "assistant", "content": "ok"}]
        ok = sync2.finish({"ok": True, "promptTerminal": True, "conversationId": "new-1"},
                          final_msgs[-1], final_msgs)
        self.assertEqual(ok, {"settled": "terminal"})
        self.assertEqual(sync2.record()["conversationId"], "new-1")
        self.assertEqual(sync2.record()["lastStepIdx"], -1)

    def test_aborted_and_unconfirmed_and_load_failed(self):
        sync = AcpHistorySync(msgs()[:2])
        sync.bound("t"); sync.dispatching()
        self.assertEqual(sync.finish({"aborted": True}, {"role": "assistant", "content": "x"}, msgs()[:2]),
                         {"settled": "invalidated", "reason": "interrupted"})
        self.assertIsInstance(sync.record()["sync"]["invalidReason"], str)
        sync.load_failed({"prompt": "retry"})
        self.assertEqual(sync.plan["kind"], "rebuild")
        sync.bound("t2"); sync.dispatching()
        self.assertEqual(sync.finish({"ok": True, "promptTerminal": True},
                                     {"role": "assistant", "content": "a"}, msgs()[:2] + [{"role": "assistant", "content": "a"}]),
                         {"settled": "terminal"})
        sync2 = AcpHistorySync(msgs()[:1])
        sync2.bound("t"); sync2.dispatching()
        self.assertEqual(sync2.finish({"ok": True, "promptAttempted": True}, {"role": "assistant", "content": "a"}, msgs()[:1]),
                         {"settled": "invalidated", "reason": "delivery-unknown"})


if __name__ == "__main__":
    unittest.main()
