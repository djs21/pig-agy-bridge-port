from __future__ import annotations
import sys, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from pabp_slices.engine.acp.driver import AcpDriver
from pabp_slices.session.store import SessionStore
from pabp_slices.turn.stream_simple import (build_session_key, create_stream_simple, extract_messages,
                                       last_user_request)
from tests.helpers import temp_home

FAKE = str(Path(__file__).parent / "fakes" / "fake_acp_server.py")


class RuntimeStub:
    def __init__(self, tmp, env=None):
        self.config = SimpleNamespace(defaultModel="gemini-3-8-flash", profile=None, leanAgentOptIn=False,
                                      acp_usage_estimate="estimate", mode="accept-edits", skip_permissions=True)
        self.stores = {}
        self.drivers = {}
        self.cwd = tmp
        self.catalog = []
        self.debug = lambda *a, **k: None
        self.env = env or {}
        self.factory_calls = 0
        self.logs = []
        self.stores[tmp] = SessionStore(Path(tmp) / "sessions.json")

        def factory(**kw):
            self.factory_calls += 1
            env2 = {"FAKE_ACP_MODE": "normal", "FAKE_ACP_USAGE": "exact"}
            env2.update(self.env)
            return AcpDriver(bin=sys.executable, binArgs=[FAKE, "acp"], cwd=kw["cwd"],
                             extraEnv=env2, onActivity=kw["on_activity"],
                             log=lambda msg, data=None: self.logs.append((msg, data)))
        self.driver_factory = factory


def options(**values):
    return SimpleNamespace(values=values)


def model():
    return {"id": "gemini-3-8-flash", "api": "agy-bridge", "provider": "antigravity",
            "cost": {"input": 1, "output": 2, "cacheRead": 0, "cacheWrite": 0}}


class StreamSimpleTest(unittest.TestCase):
    def collect(self, stream, timeout=5):
        end = time.time() + timeout
        events = []
        it = stream.events()
        while time.time() < end:
            try:
                events.append(next(it))
            except StopIteration:
                return events
        return events

    def test_extract_helpers(self):
        messages = [{"role": "user", "content": [{"type": "text", "text": "hi"},
                                                 {"type": "image", "data": "AAA=", "mimeType": "image/png"}]},
                    {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}]
        self.assertEqual(len(extract_messages({"messages": messages})), 2)
        self.assertEqual(last_user_request(messages)[0], "hi")
        self.assertEqual(last_user_request(messages)[1], [{"data": "AAA=", "mimeType": "image/png"}])

    def test_stream_simple_events_binding_and_reuse(self):
        with temp_home() as tmp:
            rt = RuntimeStub(tmp)
            cb = create_stream_simple(rt)
            ctx = {"sessionId": "s-1", "messages": [{"role": "user", "content": [{"type": "text", "text": "Hi"}]}]}
            stream = cb(model(), ctx, options(sessionId="s-1", cwd=tmp))
            events = self.collect(stream)
            kinds = [e["type"] for e in events]
            self.assertIn("start", kinds); self.assertIn("text_delta", kinds); self.assertIn("done", kinds)
            text = "".join(e["delta"] for e in events if e["type"] == "text_delta")
            self.assertEqual(text, "Hello world")
            done = [e for e in events if e["type"] == "done"][0]["message"]
            self.assertEqual(done["stopReason"], "stop")
            self.assertEqual(done["usage"]["input"], 10)
            self.assertEqual(done["usage"]["output"], 5)
            self.assertAlmostEqual(done["usage"]["cost"]["input"], 10 / 1_000_000)
            self.assertEqual(rt.factory_calls, 1)
            driver = rt.drivers[tmp]
            self.assertEqual(driver.stats["sessionsCreated"], 1)
            # binding persisted
            key = build_session_key(ctx, options(sessionId="s-1"), rt, tmp)
            store = rt.stores[tmp]
            rec = store.get(key)
            self.assertIsNotNone(rec)
            self.assertEqual(rec["conversationId"], "sess-1")
            self.assertEqual(rec["engine"], "acp")
            # second call reuses session
            ctx2 = {"sessionId": "s-1", "messages": ctx["messages"] + [
                {"role": "assistant", "content": [{"type": "text", "text": "Hello world"}]},
                {"role": "user", "content": [{"type": "text", "text": "Followup"}]}]}
            stream2 = cb(model(), ctx2, options(sessionId="s-1", cwd=tmp))
            events2 = self.collect(stream2)
            self.assertTrue(any(e["type"] == "done" for e in events2))
            self.assertEqual(driver.stats["sessionsCreated"], 1)
            driver.close()

    def test_aggregate_acp_usage_does_not_fill_pig_context(self):
        with temp_home() as tmp:
            rt = RuntimeStub(tmp, env={"FAKE_ACP_USAGE": "aggregate"})
            ctx = {"messages": [{"role": "user", "content": "Hi"}]}
            mdl = {**model(), "contextWindow": 1_000_000}
            try:
                events = self.collect(create_stream_simple(rt)(mdl, ctx, options(cwd=tmp)))
                usage = next(e["message"]["usage"] for e in events if e["type"] == "done")
                self.assertEqual(usage["totalTokens"], 6)
                self.assertEqual((usage["input"], usage["output"], usage["cacheRead"]),
                                 (155274, 18861, 2491107))
                self.assertAlmostEqual(usage["cost"]["total"], (155274 + 2 * 18861) / 1_000_000)
            finally:
                rt.drivers[tmp].close()

    def test_sdk_four_arg_callback(self):
        with temp_home() as tmp:
            rt = RuntimeStub(tmp)
            cb = create_stream_simple(rt)
            ctx = {"sessionId": "s-4", "messages": [{"role": "user", "content": [{"type": "text", "text": "Hi"}]}]}
            stream = cb(object(), model(), ctx, options(sessionId="s-4", cwd=tmp))
            events = self.collect(stream)
            self.assertTrue(any(e["type"] == "done" for e in events))
            driver = rt.drivers.get(tmp)
            if driver: driver.close()

    def test_tool_park_resume_with_wrapper_replay(self):
        from pabp_slices.tools.wrapper import register_antigravity_wrapper
        from pabp_slices.turn.native_tools import WrapperReplay
        from pabp_slices.turn.roundtrip import ToolRoundTrips
        from tests.helpers import FakeExt
        with temp_home() as tmp:
            rt = RuntimeStub(tmp, env={"FAKE_ACP_MODE": "tool"})
            rt.replay = WrapperReplay()
            rt.round_trips = ToolRoundTrips(park_timeout_ms=5000)
            reg = register_antigravity_wrapper(FakeExt(), rt)
            cb = create_stream_simple(rt)
            ctx = {"sessionId": "s-tool", "messages": [{"role": "user", "content": [{"type": "text", "text": "Hi"}]}]}
            events = self.collect(cb(model(), ctx, options(sessionId="s-tool", cwd=tmp)))
            done = [e for e in events if e["type"] == "done"][0]
            self.assertEqual(done["reason"], "toolUse")
            calls = [b for b in done["message"]["content"] if b["type"] == "toolCall"]
            self.assertEqual([c["name"] for c in calls], ["antigravity"])
            self.assertNotIn("run_command", [b.get("name") for b in done["message"]["content"]])
            out = reg["execute"](object(), {"tool": "run_command", "key": calls[0]["arguments"]["key"]})
            self.assertEqual(out["content"][0]["text"], "old agy output")
            ctx2 = {"sessionId": "s-tool", "messages": ctx["messages"] + [
                {"role": "assistant", "content": [calls[0]], "stopReason": "toolUse"},
                {"role": "toolResult", "toolCallId": calls[0]["id"], "toolName": "antigravity",
                 "content": [{"type": "text", "text": "old agy output"}], "isError": False}]}
            events2 = self.collect(cb(model(), ctx2, options(sessionId="s-tool", cwd=tmp)))
            done2 = [e for e in events2 if e["type"] == "done"][0]
            self.assertEqual(done2["reason"], "stop")
            text = "".join(e.get("delta", "") for e in events2 if e["type"] == "text_delta")
            self.assertEqual(text, "Done")
            self.assertEqual(rt.round_trips.pending_ids, [])
            driver = rt.drivers.get(tmp)
            if driver: driver.close()

    def test_skip_permissions_config_controls_agy_permission(self):
        with temp_home() as tmp:
            rt = RuntimeStub(tmp, env={"FAKE_ACP_MODE": "permission"})
            rt.config.skip_permissions = True
            cb = create_stream_simple(rt)
            ctx = {"sessionId": "p-1", "messages": [{"role": "user", "content": [{"type": "text", "text": "Hi"}]}]}
            self.collect(cb(model(), ctx, options(sessionId="p-1", cwd=tmp)))
            perm = [d for m, d in rt.logs if m == "permission"]
            self.assertEqual(perm[-1]["optionId"], "allow1")
            rt.config.skip_permissions = False
            ctx2 = {"sessionId": "p-1", "messages": ctx["messages"] + [
                {"role": "assistant", "content": [{"type": "text", "text": "Hello world"}]},
                {"role": "user", "content": [{"type": "text", "text": "Again"}]}]}
            self.collect(cb(model(), ctx2, options(sessionId="p-1", cwd=tmp)))
            perm = [d for m, d in rt.logs if m == "permission"]
            self.assertEqual(perm[-1]["optionId"], "reject1")
            rt.drivers[tmp].close()

    def test_error_and_cancellation(self):
        with temp_home() as tmp:
            rt = RuntimeStub(tmp, env={"FAKE_ACP_MODE": "hang"})
            cb = create_stream_simple(rt)
            sig = threading.Event()
            ctx = {"sessionId": "s-2", "messages": [{"role": "user", "content": "go"}]}
            stream = cb(model(), ctx, options(sessionId="s-2", cwd=tmp, signal=sig))
            threading.Timer(0.15, sig.set).start()
            events = self.collect(stream)
            done = [e for e in events if e["type"] == "done"]
            self.assertTrue(done or events[-1]["type"] == "error")
            self.assertTrue(any(e["type"] in ("done", "error") for e in events))
            driver = rt.drivers.get(tmp)
            if driver: driver.close()

    def test_dead_binding_recovery_clears_store(self):
        with temp_home() as tmp:
            rt = RuntimeStub(tmp, env={"FAKE_ACP_LOAD_FAIL": "1"})
            cb = create_stream_simple(rt)
            ctx = {"sessionId": "s-3", "messages": [{"role": "user", "content": "Hi"}]}
            key = build_session_key(ctx, options(sessionId="s-3"), rt, tmp)
            store = rt.stores.setdefault(tmp, SessionStore())
            store.set(key, {"conversationId": "dead-conv", "lastStepIdx": -1, "lastMessageCount": 0,
                            "sync": {"version": 1, "epoch": 0}})
            stream = cb(model(), ctx, options(sessionId="s-3", cwd=tmp))
            events = self.collect(stream)
            text = "".join(e.get("delta", "") for e in events if e["type"] == "text_delta")
            self.assertEqual(text, "Hello world")
            # dead binding is replaced by the recovered fresh conversation
            rec = store.get(key)
            self.assertIsNotNone(rec)
            self.assertEqual(rec["conversationId"], "sess-1")
            driver = rt.drivers.get(tmp)
            if driver:
                driver.close()
                time.sleep(0.1)


if __name__ == "__main__":
    unittest.main()
