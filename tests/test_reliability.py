from __future__ import annotations
import json, os, tempfile, threading, time, unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from bridge_kernel.process import spawn_detached
from bridge_kernel.runtime import Runtime
from bridge_slices.engine.stream_json.driver import StreamJsonDriver
from bridge_slices.engine.types import TurnRequest
from bridge_slices.mcp.protocol import McpProtocol, text_content
from bridge_slices.mcp.server import start_mcp_server
from bridge_slices.session.store import SessionStore
from bridge_slices.tools.web_tools import run_web_agent, sweep_stale_web_agents

FAKE_SJ = str(Path(__file__).parent / "fakes" / "fake_stream_json.py")
FAKE_WEB = Path(__file__).parent / "fakes" / "fake_web_soak.py"


class ReliabilityTest(unittest.TestCase):
    def test_concurrent_sessions_turn_queue_and_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp) / "sessions.json")
            def worker(i):
                store.set(f"k{i}", {"conversationId": f"conv-{i}", "lastStepIdx": i})
                return store.get(f"k{i}")["conversationId"]
            with ThreadPoolExecutor(max_workers=8) as ex:
                results = list(ex.map(worker, range(24)))
            self.assertEqual(results, [f"conv-{i}" for i in range(24)])
            self.assertEqual(len(store.keys()), 24)
            # concurrent stream-json turns
            def turn(i):
                d = StreamJsonDriver(bin=FAKE_SJ, extraEnv={"FAKE_SJ_MODE": "success"})
                try:
                    out = d.run_turn(TurnRequest(cwd=tmp, model="gemini-3.8-flash", prompt=f"p{i}")).outcome.result(timeout=8)
                    return out.status, out.response, out.conversation_id
                finally:
                    d.close()
            with ThreadPoolExecutor(max_workers=6) as ex:
                outs = list(ex.map(turn, range(12)))
            self.assertEqual(len(outs), 12)
            self.assertTrue(all(s == "OK" and r == "Hello world" and c == "conv-fake-1" for s, r, c in outs))

    def test_concurrent_mcp_and_queue_ordering(self):
        from bridge_slices.turn.queue import TurnQueue
        q = TurnQueue()
        order = []
        def job(i):
            order.append(i); time.sleep(0.002); return i * 2
        futures = [q.submit("s1", lambda i=i: job(i)) for i in range(10)]
        self.assertEqual([f.future.result(timeout=3) for f in futures], [i * 2 for i in range(10)])
        self.assertEqual(order, list(range(10)))
        h = start_mcp_server(list_tools=lambda: [{"name": "echo", "inputSchema": {"type": "object"}}],
                             call_tool=lambda n, a: text_content(str(a.get("x"))), token="z" * 24)
        try:
            import http.client
            def call(i):
                c = http.client.HTTPConnection("127.0.0.1", h.port, timeout=5)
                body = json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                   "params": {"name": "echo", "arguments": {"x": i}}})
                c.request("POST", "/mcp", body, {"content-type": "application/json", "x-bridge-token": "z" * 24})
                data = json.loads(c.getresponse().read()); c.close()
                return json.loads(data["result"]["content"][0]["text"])
            with ThreadPoolExecutor(max_workers=8) as ex:
                vals = list(ex.map(call, range(20)))
            self.assertEqual(sorted(vals), list(range(20)))
        finally:
            h.stop()

    def test_soak_no_process_or_temp_leaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            agents = Path(tmp) / "agents"; cwd = Path(tmp) / "cwd"; cwd.mkdir()
            FAKE_WEB.write_text(r'''#!/usr/bin/env python3
import json, os, sys, time
print(json.dumps({"event":"step_update","step_update":{"step_type":"tool","state":"DONE","tool_name":"search_web"}}), flush=True)
print(json.dumps({"event":"result","result":{"status":"SUCCESS","response":"ok"}}), flush=True)
''')
            os.chmod(FAKE_WEB, 0o755)
            for i in range(12):
                d = StreamJsonDriver(bin=FAKE_SJ, extraEnv={"FAKE_SJ_MODE": "success"})
                out = d.run_turn(TurnRequest(cwd=tmp, model="m", prompt="hi")).outcome.result(timeout=5)
                self.assertEqual(out.status, "OK"); d.close()
                r = run_web_agent(prompt="q", gated_tool="search_web", bin=str(FAKE_WEB), agents_root=agents, cwd=str(cwd))
                self.assertTrue(r["ok"], r)
            self.assertEqual(list(agents.iterdir()), [])
            # no lingering test child matching unique prompt env? check /proc children of current process
            children = []
            for p in Path("/proc").iterdir():
                if not p.name.isdigit(): continue
                try:
                    stat = (p / "stat").read_text().rsplit(")", 1)[1].split()
                    ppid = int(stat[1])
                    cmd = (p / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
                    if ppid == os.getpid() and ("fake_stream_json" in cmd or "fake_web" in cmd):
                        children.append((p.name, cmd))
                except Exception:
                    pass
            self.assertEqual(children, [])
            # temp staging sweep works
            stale = agents / "pi-bridge-web-dead"; stale.mkdir(); (stale / ".pid").write_text("999999999")
            self.assertEqual(sweep_stale_web_agents(agents), 1)

    def test_basic_latency_benchmark(self):
        proto = McpProtocol(list_tools=lambda: [{"name": "x"}], call_tool=lambda n, a: text_content("y"))
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "x", "arguments": {}}}
        t0 = time.perf_counter()
        for _ in range(500):
            res = proto.handle(msg)
            self.assertIn("result", res)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 3.0)
        # store write benchmark 50 writes should stay under 5s
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp) / "s.json")
            t0 = time.perf_counter()
            for i in range(50):
                store.set(f"k{i}", {"conversationId": f"c{i}", "lastStepIdx": i})
            self.assertLess(time.perf_counter() - t0, 5.0)
            self.assertEqual(len(store.keys()), 50)


if __name__ == "__main__": unittest.main()
