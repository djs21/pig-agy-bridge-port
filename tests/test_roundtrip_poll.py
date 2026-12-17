from __future__ import annotations
import threading, time, unittest
from bridge_slices.turn.roundtrip import ToolRoundTrips
from bridge_slices.turn.poll_fold import PollRunFolder


class RoundTripTest(unittest.TestCase):
    def test_park_unpark_fast_and_tombstone(self):
        store = ToolRoundTrips()
        events = []
        store._on_change = lambda ev, data: events.append((ev, data))
        entry = store.park("c1", "read_file", args={"path": "a"})
        self.assertEqual(store.pending_ids, ["c1"])
        self.assertTrue(store.can_carry("c1"))
        self.assertTrue(store.unpark("c1", {"content": "hi"}))
        self.assertEqual(entry.future.result(timeout=1), {"content": "hi"})
        self.assertEqual(store.pending_ids, [])
        self.assertFalse(store.unpark("missing", 1))
        self.assertEqual([e for e, _ in events], ["parked", "unparked"])

    def test_fail_creates_dead_tombstone_and_abort(self):
        store = ToolRoundTrips()
        e = store.park("c1", "bash", kind="bridge")
        self.assertTrue(store.fail("c1", "turn died"))
        with self.assertRaises(RuntimeError):
            e.future.result(timeout=1)
        self.assertEqual(store.dead_ids, ["c1"])
        self.assertEqual(store.consume_dead("c1")["reason"], "turn died")
        self.assertIsNone(store.consume_dead("c1"))
        # abort fails escalated too, fail_all skips escalated
        a = store.park("a", "x", kind="bridge", escalate_after_ms=1000)
        store.escalate("a")
        b = store.park("b", "y", kind="bridge")
        self.assertEqual(store.claim_all_undelivered(), [])
        self.assertTrue(store.settle_escalated("a", "done-result"))
        claimed = store.claim_all_undelivered()
        self.assertEqual(len(claimed), 1); self.assertEqual(claimed[0].call_id, "a")
        self.assertTrue(store.mark_delivered("a"))
        store.fail_all("turn end", include_escalated=True)
        self.assertEqual(store.pending_ids, [])
        self.assertEqual(store.abort_all("x"), 0)

    def test_escalation_poll_still_running_and_wait(self):
        store = ToolRoundTrips(escalate_after_ms=50)
        e = store.park("c1", "git_commit", kind="bridge")
        view = store.escalate("c1")
        self.assertEqual(view.state, "running")
        self.assertEqual(e.future.result(timeout=1)["poll"], True)
        self.assertEqual(store.note_still_running_poll("c1"), 1)
        self.assertTrue(store.settle_escalated("c1", "committed"))
        self.assertTrue(store.wait_for_settle("c1", 500))
        polled = store.poll("c1")
        self.assertEqual(polled.state, "done"); self.assertEqual(polled.result, "committed")
        self.assertEqual(polled.poll_count, 1)
        store.stamp_conversation("conv-1")
        claimed = store.claim_undelivered("c1")
        self.assertEqual(claimed.conversation_id, "conv-1")
        self.assertTrue(claimed.claimed)
        self.assertIsNone(store.claim_undelivered("c1"))
        store.unclaim("c1")
        self.assertTrue(store.claim_undelivered("c1").claimed)
        self.assertTrue(store.mark_delivered("c1"))
        self.assertIsNone(store.claim_undelivered("c1"))

    def test_timeout_expires_and_abort_all(self):
        store = ToolRoundTrips(park_timeout_ms=40)
        timed_out = threading.Event()
        store.park("c1", "slow", timeout_ms=40, on_timeout=timed_out.set)
        self.assertTrue(timed_out.wait(1))
        self.assertEqual(store.dead_ids, ["c1"])
        store.park("c2", "x", kind="rt", timeout_ms=5000)
        self.assertEqual(store.abort_all("shutdown"), 1)
        self.assertEqual(store.pending_ids, [])


class PollFolderTest(unittest.TestCase):
    def test_fold_counts_switch_state_and_flush(self):
        f = PollRunFolder()
        t0 = "2026-01-01T00:00:00.000Z"
        self.assertIsNone(f.add("git_commit", "running", t0))
        self.assertIsNone(f.add("git_commit", "done", "2026-01-01T00:00:01.000Z"))
        self.assertEqual(f.open["count"], 2); self.assertEqual(f.open["state"], "done")
        # sticky strongest state
        f.add("git_commit", "running", "2026-01-01T00:00:02.000Z")
        self.assertEqual(f.open["state"], "done")
        closed = f.add("deploy", "running", "2026-01-01T00:00:03.000Z")
        self.assertEqual(closed["target"], "git_commit"); self.assertEqual(closed["count"], 3)
        self.assertEqual(f.open["target"], "deploy")
        f.add("deploy", "failed", "2026-01-01T00:00:04.000Z")
        flushed = f.flush()
        self.assertEqual(flushed["state"], "failed"); self.assertEqual(flushed["count"], 2)
        self.assertIsNone(f.flush())
        self.assertIsNone(f.open)
        f.add("x", "unknown", t0)
        self.assertEqual(f.open["state"], "running")


if __name__ == "__main__":
    unittest.main()
