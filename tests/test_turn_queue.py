from __future__ import annotations
import threading, time, unittest
from pabp_slices.turn.queue import TurnQueue, ensure_queued_message_defaults


class QueueTest(unittest.TestCase):
    def test_serial_per_session_and_parallel_sessions(self):
        q = TurnQueue()
        events, order = [], []
        gate = threading.Event()
        def task(name, wait=False):
            def run():
                if wait: gate.wait(2)
                order.append(name)
                return name
            return run
        t1 = q.submit("a", task("a1", wait=True))
        # Wait until t1 is actually the active turn before enqueueing t2; submit()
        # intentionally releases its lock while the worker starts.
        deadline = time.time() + 2
        while not q.is_active("a") and time.time() < deadline:
            time.sleep(0.001)
        t2 = q.submit("a", task("a2"))
        t3 = q.submit("b", task("b1"))
        self.assertTrue(t3.future.result(timeout=2) == "b1")
        self.assertEqual(q.pending_count("a"), 1)
        self.assertTrue(q.is_active("a"))
        gate.set()
        self.assertEqual(t1.future.result(timeout=2), "a1")
        self.assertEqual(t2.future.result(timeout=2), "a2")
        self.assertEqual(set(order), {"a1", "a2", "b1"})
        self.assertLess(order.index("a1"), order.index("a2"))
        self.assertTrue(q.wait_idle("a", timeout=2))

    def test_steer_runs_before_pending(self):
        q = TurnQueue()
        gate = threading.Event(); order = []
        q.submit("s", lambda: (gate.wait(2), order.append("active"), "active")[2])
        time.sleep(0.03)
        p = q.submit("s", lambda: order.append("pending") or "pending")
        s = q.steer("s", lambda: order.append("steer") or "steer")
        gate.set()
        s.future.result(timeout=2); p.future.result(timeout=2)
        self.assertEqual(order, ["active", "steer", "pending"])

    def test_abort_cancels_pending_and_active_hook(self):
        q = TurnQueue()
        gate = threading.Event(); cancelled = []
        def active():
            gate.wait(2); return "done"
        t1 = q.submit("s", active, cancel_hook=lambda: (cancelled.append(1), gate.set()))
        time.sleep(0.03)
        t2 = q.submit("s", lambda: "never")
        res = q.abort("s")
        self.assertTrue(res["activeCancelled"]); self.assertEqual(res["cleared"], 1)
        self.assertEqual(t1.future.result(timeout=2), "done")
        self.assertTrue(t2.future.cancelled())
        self.assertEqual(q.abort("missing"), {"aborted": False, "cleared": 0})
        self.assertEqual(q.abort_all(), 0)

    def test_exception_propagates_and_queue_continues(self):
        q = TurnQueue()
        t1 = q.submit("s", lambda: (_ for _ in ()).throw(ValueError("bad")))
        with self.assertRaises(ValueError):
            t1.future.result(timeout=2)
        t2 = q.submit("s", lambda: "ok")
        self.assertEqual(t2.future.result(timeout=2), "ok")

    def test_queued_message_defaults(self):
        self.assertEqual(ensure_queued_message_defaults({}, 2), {"queued": True, "steering": False, "position": 2})
        self.assertEqual(ensure_queued_message_defaults({"queued": False, "steering": True, "position": 1, "x": 1}, 5),
                         {"queued": False, "steering": True, "position": 1, "x": 1})


if __name__ == "__main__":
    unittest.main()
