from __future__ import annotations
import time, unittest
from bridge_slices.tools.background_watch import (CUSTOM_TYPE, UNTRUSTED_BANNER, WATCH_CAP_MS, WATCH_POLL_MS,
    WATCH_QUIET_MS, arm_background_watch, build_task_wake_content, looks_background_native_call,
    make_watch_entries, rearm_plans_from_entries)


class BackgroundWatchTest(unittest.TestCase):
    def test_pure_helpers(self):
        self.assertTrue(looks_background_native_call({"WaitMsBeforeAsync": 500}))
        self.assertFalse(looks_background_native_call({"WaitMsBeforeAsync": 0}))
        self.assertFalse(looks_background_native_call({"WaitMsBeforeAsync": "500"}))
        self.assertFalse(looks_background_native_call({"WaitMsBeforeAsync": True}))
        self.assertFalse(looks_background_native_call({}))
        tasks = [{"id": 2, "logPath": "/l/2", "tailText": " output\n"}, {"id": 3, "logPath": "/l/3", "tailText": ""}]
        c = build_task_wake_content(tasks, "settled", 31)
        self.assertIn("no writer observed on task-2, task-3", c); self.assertIn("not a completion fact", c)
        self.assertIn("UNTRUSTED", c); self.assertIn("/l/2", c); self.assertIn("(empty log)", c)
        self.assertIn(UNTRUSTED_BANNER, c)
        g = build_task_wake_content(tasks, "gaveup", 1800)
        self.assertIn("stopped watching after 1800s", g); self.assertIn("still showed activity", g)

    def test_rearm_plans(self):
        now = 100_000
        entries = [
            make_watch_entries("armed", "c1", now - 1000, turnStartMs=5),
            make_watch_entries("armed", "c2", now - 1000),
            make_watch_entries("settled", "c2", now - 1000),
            make_watch_entries("armed", "c3", now - WATCH_CAP_MS - 1),
            {"customType": "other", "data": {"kind": "armed", "conversationId": "x", "armedAt": 1}},
            {"customType": CUSTOM_TYPE, "data": None},
            {"customType": CUSTOM_TYPE, "data": {"kind": "armed", "armedAt": 1}},
        ]
        out = rearm_plans_from_entries(entries, now=now)
        self.assertEqual([p["conversationId"] for p in out["plans"]], ["c1"])
        self.assertEqual(out["plans"][0]["turnStartMs"], 5)
        self.assertEqual([p["conversationId"] for p in out["expired"]], ["c3"])
        self.assertEqual(rearm_plans_from_entries([], now=now), {"plans": [], "expired": []})

    def fake_clock(self):
        clock = {"t": 0.0}
        def now(): return clock["t"]
        def sleep(ms): clock["t"] += ms
        return clock, now, sleep

    def test_settled_after_quiet_without_active(self):
        clock, now, sleep = self.fake_clock()
        tasks = [{"id": 1, "logPath": "/l/1", "bytes": 10, "modifiedMs": 5, "active": True, "livenessKnown": True}]
        wakes = []; settles = []; logs = []
        state1 = {"n": 0}
        def list_tasks(d):
            state1["n"] += 1
            return [dict(tasks[0], active=state1["n"] < 3)]
        h = arm_background_watch({"conversationId": "c", "conversationDir": "/d", "turnStartMs": 1,
            "listTasks": list_tasks, "tail": lambda p: "tail", "sendWake": wakes.append,
            "onSettle": settles.append, "log": lambda *a: logs.append(a), "sleep": sleep, "now": now,
            "pollMs": 100, "quietMs": 300, "capMs": 5000})
        h._thread.join(2)
        self.assertTrue(h.stopped); self.assertEqual(len(wakes), 1)
        self.assertIn("no writer observed on task-1", wakes[0]); self.assertEqual(settles[0]["outcome"], "settled")
        self.assertEqual(settles[0]["taskIds"], [1])
        # task active -> never settles until cap, then gaveup wake
        clock2, now2, sleep2 = self.fake_clock()
        tasks[:] = [{"id": 2, "logPath": "/l/2", "bytes": 1, "modifiedMs": 5, "active": True, "livenessKnown": True}]
        wakes2 = []
        h2 = arm_background_watch({"conversationId": "c", "conversationDir": "/d", "turnStartMs": 1,
            "listTasks": lambda d: list(tasks), "tail": lambda p: "x", "sendWake": wakes2.append,
            "sleep": sleep2, "now": now2, "pollMs": 100, "quietMs": 300, "capMs": 350})
        h2._thread.join(2)
        self.assertEqual(len(wakes2), 1); self.assertIn("stopped watching", wakes2[0])
        # log growing resets unchangedSince; becomes idle after last growth then settles
        clock3, now3, sleep3 = self.fake_clock()
        state = {"n": 0}
        seq = [
            [{"id": 3, "logPath": "/l/3", "bytes": 5, "modifiedMs": 10, "active": True, "livenessKnown": True}],
            [{"id": 3, "logPath": "/l/3", "bytes": 8, "modifiedMs": 10, "active": True, "livenessKnown": True}],
            [{"id": 3, "logPath": "/l/3", "bytes": 8, "modifiedMs": 10, "active": False, "livenessKnown": True}],
        ]
        def lt(d):
            i = min(state["n"], len(seq) - 1); state["n"] += 1; return [dict(x) for x in seq[i]]
        wakes3 = []
        h3 = arm_background_watch({"conversationId": "c", "conversationDir": "/d", "turnStartMs": 1,
            "listTasks": lt, "tail": lambda p: "grew", "sendWake": wakes3.append,
            "sleep": sleep3, "now": now3, "pollMs": 100, "quietMs": 250, "capMs": 5000})
        h3._thread.join(2)
        self.assertEqual(len(wakes3), 1)

    def test_baseline_and_spurious(self):
        clock, now, sleep = self.fake_clock()
        # Poll 1: finished task already inactive with livenessKnown true -> baseline skips, stays everSeen False
        stale = [{"id": 9, "logPath": "/l/9", "bytes": 5, "modifiedMs": 20, "active": False, "livenessKnown": True}]
        wakes = []; settles = []
        h = arm_background_watch({"conversationId": "c", "conversationDir": "/d", "turnStartMs": 1,
            "listTasks": lambda d: list(stale), "tail": lambda p: "", "sendWake": wakes.append,
            "onSettle": settles.append, "sleep": sleep, "now": now, "pollMs": 100, "quietMs": 300, "capMs": 5000})
        h._thread.join(2)
        self.assertEqual(wakes, [])
        self.assertEqual(settles[0], {"outcome": "settled", "taskIds": []})
        # No livenessKnown and untouched -> baseline skip, quiet stop
        clock2, now2, sleep2 = self.fake_clock()
        unknown = [{"id": 10, "logPath": "/l/10", "bytes": 1, "modifiedMs": 20, "active": False, "livenessKnown": False}]
        wakes2 = []
        h2 = arm_background_watch({"conversationId": "c", "conversationDir": "/d", "turnStartMs": 1,
            "listTasks": lambda d: list(unknown), "tail": lambda p: "", "sendWake": wakes2.append,
            "sleep": sleep2, "now": now2, "pollMs": 100, "quietMs": 300, "capMs": 5000})
        h2._thread.join(2)
        self.assertEqual(wakes2, [])
        # Baseline task later grows -> drops skip and tracks/wakes
        clock3, now3, sleep3 = self.fake_clock()
        state = {"n": 0, "tasks": unknown}
        def lt(d):
            state["n"] += 1
            if state["n"] >= 2:
                return [{"id": 10, "logPath": "/l/10", "bytes": 2, "modifiedMs": 25, "active": True, "livenessKnown": True}]
            return list(unknown)
        wakes3 = []
        h3 = arm_background_watch({"conversationId": "c", "conversationDir": "/d", "turnStartMs": 1,
            "listTasks": lt, "tail": lambda p: "new", "sendWake": wakes3.append,
            "sleep": sleep3, "now": now3, "pollMs": 100, "quietMs": 300, "capMs": 700})
        h3._thread.join(2)
        self.assertEqual(len(wakes3), 1)
        # scan error tolerated, stop() cancels
        clock4, now4, sleep4 = self.fake_clock()
        def broken(d): raise RuntimeError("scan fail")
        h4 = arm_background_watch({"conversationId": "c", "conversationDir": "/d", "turnStartMs": 1,
            "listTasks": broken, "tail": lambda p: "", "sendWake": lambda c: None,
            "sleep": sleep4, "now": now4, "pollMs": 100, "quietMs": 300, "capMs": 5000})
        h4.stop(); h4._thread.join(2); self.assertTrue(h4.stopped)
        # missing log dir vanishes -> settled twin with no wake
        clock5, now5, sleep5 = self.fake_clock()
        h5 = arm_background_watch({"conversationId": "c", "conversationDir": "/d", "turnStartMs": 1,
            "listTasks": lambda d: [], "tail": lambda p: "", "sendWake": lambda c: None,
            "sleep": sleep5, "now": now5, "pollMs": 100, "quietMs": 300, "capMs": 5000})
        h5._thread.join(2); self.assertTrue(h5.stopped)


if __name__ == "__main__": unittest.main()
