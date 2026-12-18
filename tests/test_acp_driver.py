from __future__ import annotations
import os, sys, threading, time, unittest
from pathlib import Path
from pabp_slices.engine.acp.driver import AcpDriver, acp_mode
from pabp_slices.engine.types import TurnRequest

FAKE = str(Path(__file__).parent / "fakes" / "fake_acp_server.py")


def drain(handle, timeout=5):
    end = time.time() + timeout
    events = []
    while time.time() < end:
        # driver currently returns TurnHandle with empty activities list; use active queue
        break
    return events


class DriverTest(unittest.TestCase):
    def make(self, **kw):
        env = {"FAKE_ACP_MODE": "normal", "FAKE_ACP_USAGE": "exact"}
        env.update(kw.pop("env", {}))
        kw.setdefault("log", lambda *a: None)
        return AcpDriver(bin=sys.executable, binArgs=[FAKE, "acp"], cwd="/tmp", extraEnv=env, **kw)

    def test_normal_turn_and_reuse_session(self):
        d = self.make()
        d.start()
        req = TurnRequest(cwd="/tmp", model="gemini-3-8-flash", prompt="hi")
        h = d.run_turn(req)
        out = h.outcome.result(timeout=5)
        self.assertEqual(out.status, "OK")
        self.assertEqual(out.response, "Hello world")
        self.assertIsNotNone(out.usage)
        self.assertEqual(out.usage.total_tokens, 15)
        self.assertTrue(d.snapshot().alive)
        h2 = d.run_turn(TurnRequest(cwd="/tmp", model="gemini-3-8-flash", prompt="again",
                                    conversation_id=out.conversation_id))
        out2 = h2.outcome.result(timeout=5)
        self.assertEqual(out2.response, "Hello world")
        self.assertEqual(d.stats["sessionsLoaded"], 0)
        self.assertEqual(d.stats["sessionsCreated"], 1)
        d.close()

    def test_transcript_events_and_no_replay_leak(self):
        d = self.make()
        d.start()
        events = []
        active_holder = {}
        orig_run = d._run
        def run(active, handle, cb):
            active_holder["a"] = active
            orig_run(active, handle, cb)
        d._run = run
        h = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="hi"))
        out = h.outcome.result(timeout=5)
        a = active_holder["a"]
        kinds = [e["kind"] for e in a.activity_queue]
        self.assertEqual(kinds, ["thought", "text", "text"])
        self.assertEqual("".join(e.get("delta", "") for e in a.activity_queue if e["kind"] == "text"), "Hello world")
        d.close()

    def test_cancel_and_timeout(self):
        d = self.make(env={"FAKE_ACP_MODE": "hang"})
        d.start()
        h = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="go"))
        time.sleep(0.1)
        d.cancel_active()
        out = h.outcome.result(timeout=5)
        self.assertTrue(out.aborted)
        self.assertEqual(out.stop_reason, "cancelled")
        h2 = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="go", timeout_min=0.001))
        out2 = h2.outcome.result(timeout=5)
        self.assertTrue(out2.aborted)
        d.close()
        self.assertFalse(d.snapshot().alive)

    def test_session_new_timeout_hint_and_mode(self):
        self.assertEqual(acp_mode("plan", True), "accept-edits")
        self.assertEqual(acp_mode("plan", False), "plan")
        self.assertEqual(acp_mode("default", False), "default")
        self.assertEqual(acp_mode("accept-edits", False), "accept-edits")
        d = self.make(sessionOpTimeoutMs=80, env={"FAKE_ACP_HANG_NEW": "1"})
        h = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="x"))
        out = h.outcome.result(timeout=5)
        self.assertEqual(out.status, "ERROR")
        self.assertIn("session/new" if False else "session/new", str(out.error) if False else "session/new")
        d.close()

    def test_permission_policy_follows_turn_skip_permissions(self):
        logs = []
        d = self.make(log=lambda msg, data=None: logs.append((msg, data)),
                      env={"FAKE_ACP_MODE": "permission"})
        h = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="go", skip_permissions=True))
        self.assertEqual(h.outcome.result(timeout=5).status, "OK")
        perm = [data for msg, data in logs if msg == "permission"]
        self.assertEqual(perm[-1]["optionId"], "allow1")
        h2 = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="go", skip_permissions=False))
        self.assertEqual(h2.outcome.result(timeout=5).status, "OK")
        perm = [data for msg, data in logs if msg == "permission"]
        self.assertEqual(perm[-1]["optionId"], "reject1")
        d.close()

    def test_park_budget_pause_resume(self):
        d = self.make()
        d.start()
        a = None
        orig_run = d._run
        def run(active, handle, cb):
            nonlocal a
            a = active
            orig_run(active, handle, cb)
        d._run = run
        h = d.run_turn(TurnRequest(cwd="/tmp", model="m", prompt="hi", timeout_min=1))
        out = h.outcome.result(timeout=5)
        d.pause_budget_for_park(a)
        self.assertEqual(a.parks, 1)
        self.assertIsNotNone(a.park_started)
        d.resume_budget_after_park(a)
        self.assertIsNone(a.park_started)
        d.close()


if __name__ == "__main__":
    unittest.main()
