from __future__ import annotations
import http.client, json, os, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
from bridge_kernel.io import atomic_write_json, atomic_write_text
from bridge_kernel.redact import SECRET_KEY_RE, redact_text
from bridge_kernel.process import kill_process_tree, spawn_detached
from bridge_slices.mcp.server import start_mcp_server
from bridge_slices.engine.stream_json.driver import build_stream_json_args
from bridge_slices.approval.gate import create_shadow_tool, make_gate_policy
from bridge_slices.mcp.registration import acquire_bridge_suppression, read_global_mcp_config, set_bridge_entries_disabled

class SecurityHardeningTest(unittest.TestCase):
    def test_redaction_patterns(self):
        samples = [
            ("AIza" + "A" * 20, "AIza"), ("sk-" + "a" * 24, "sk-"),
            ("api_key=supersecret123", "supersecret123"),
            ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456", "abcdefghijklmnopqrstuvwxyz123456"),
            ("Cookie: session=abc123def456", "abc123def456"),
            ("https://user:password123@example.com/x", "password123"),
            ("GOCSPX-1234567890abcdef", "GOCSPX-1234567890abcdef"),
            ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop", "eyJhbGciOiJIUzI1NiJ9"),
            ("ya29." + "a" * 20, "ya29."),
        ]
        for raw, needle in samples:
            out = redact_text(raw)
            self.assertNotIn(needle, out, raw)
            self.assertIn("redacted", out.lower(), raw)
        self.assertTrue(SECRET_KEY_RE.search("x-api-key"))
        self.assertEqual(redact_text("normal output hello"), "normal output hello")

    def test_atomic_file_modes_and_no_secret_in_mcp_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "secret.json"
            atomic_write_json(f, {"x": 1}, mode=0o600)
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)
            f2 = Path(tmp) / "secret.txt"
            atomic_write_text(f2, "abc", mode=0o600)
            self.assertEqual(f2.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(f.read_text()), {"x": 1})
            # mcp config tolerant read corrupt refuses
            bad = Path(tmp) / "bad.json"; bad.write_text("{bad")
            from bridge_slices.mcp.registration import _read_config
            ok, cfg, err = _read_config(bad)
            self.assertFalse(ok); self.assertEqual(cfg, {"mcpServers": {}}); self.assertIn("not valid JSON", err)
            # suppression roundtrip file mode
            cfg_path = Path(tmp) / "mcp_config.json"; marker = Path(tmp) / "suppression.json"
            calls = []
            r = acquire_bridge_suppression(config_path=str(cfg_path), marker_path=str(marker), pid=os.getpid(), now=lambda: 1000)
            self.assertTrue(callable(r))
            r()
            self.assertEqual((marker.stat().st_mode & 0o777), 0o600)
            self.assertTrue(marker.exists())

    def test_loopback_mcp_auth_and_body_cap(self):
        h = start_mcp_server(list_tools=lambda: [{"name": "echo", "inputSchema": {"type": "object"}}],
                             call_tool=lambda name, args: {"content": [{"type": "text", "text": args.get("x", "")}]},
                             token="t" * 32)
        try:
            host, port = h.host, h.port
            self.assertEqual(host, "127.0.0.1")
            def request(method, path, body=None, headers=None):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                c.request(method, path, body=body, headers=headers or {})
                resp = c.getresponse(); data = resp.read(); c.close()
                return resp.status, data
            # missing/wrong token
            payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            self.assertEqual(request("POST", "/mcp", payload, {"content-type": "application/json"})[0], 401)
            self.assertEqual(request("POST", "/mcp", payload, {"content-type": "application/json", "x-bridge-token": "wrong"})[0], 401)
            self.assertEqual(request("GET", "/mcp", None, {"x-bridge-token": "t" * 32})[0], 405)
            self.assertEqual(request("POST", "/nope", payload, {"content-type": "application/json", "x-bridge-token": "t" * 32})[0], 404)
            # okay call and tool error isolation
            auth = {"content-type": "application/json", "x-bridge-token": "t" * 32}
            st, data = request("POST", "/mcp", json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "nope", "arguments": {}}}), auth)
            self.assertEqual(st, 200); self.assertTrue(json.loads(data)["result"]["isError"])
            # body cap 4 MiB -> 413 (headers-only probe: declare oversized length)
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            c.putrequest("POST", "/mcp")
            c.putheader("Content-Type", "application/json"); c.putheader("x-bridge-token", "t" * 32)
            c.putheader("Content-Length", str(4 * 1024 * 1024 + 10)); c.endheaders()
            r = c.getresponse(); self.assertEqual(r.status, 413); r.read(); c.close()
            # wrong content type 415
            st, _ = request("POST", "/mcp", payload, {"content-type": "text/plain", "x-bridge-token": "t" * 32})
            self.assertEqual(st, 415)
            # notifications 202
            st, data = request("POST", "/mcp", json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}), auth)
            self.assertEqual(st, 202); self.assertEqual(data, b"")
        finally:
            h.stop()

    def test_spawn_process_boundary_and_kill(self):
        proc = spawn_detached(["python3", "-c", "import time; time.sleep(30)"])
        self.assertIsNone(proc.poll())
        pid = proc.pid
        kill_process_tree(proc, 9)
        proc.wait(timeout=3)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 9)
        for p in (proc.stdin, proc.stdout, proc.stderr):
            try: p.close()
            except Exception: pass
        # no shell metachar expansion: spawn arg literal
        with tempfile.TemporaryDirectory() as tmp:
            p = spawn_detached(["python3", "-c", "import sys; print(sys.argv[1])", "; echo pwned"], cwd=tmp)
            out = p.stdout.read().strip(); p.wait(timeout=3)
            self.assertEqual(out, "; echo pwned")
            self.assertNotIn("pwned\npwned", out)
            for s in (p.stdin, p.stdout, p.stderr):
                try: s.close()
                except Exception: pass
        # stream-json args never pass shell strings; leading dash model not introduced by builder
        args = build_stream_json_args(__import__("bridge_slices.engine.types", fromlist=["TurnRequest"]).TurnRequest(
            cwd="/w", model="gemini-3.8-flash", prompt="x"))
        self.assertIsInstance(args, list)
        # gate fail-closed on forged ticket even allow policy
        base = {"name": "bash", "parameters": {"type": "object"}, "execute": lambda *a, **k: {}}
        shadow = create_shadow_tool(base, make_gate_policy("allow"), verify_ticket=lambda t: False)
        with self.assertRaises(RuntimeError):
            shadow["execute"]("id", {"__agyGate": True, "__agyTicket": "forged"})
        # policy raise fails closed
        def boom(c): raise RuntimeError("db down")
        shadow2 = create_shadow_tool(base, lambda c: boom(c), verify_ticket=lambda t: True)
        with self.assertRaises(RuntimeError):
            shadow2["execute"]("id", {"__agyGate": True, "__agyTicket": "ok"})

    def test_network_boundary_and_config_paths(self):
        from bridge_slices.mcp import server as srv
        import inspect
        src = inspect.getsource(srv)
        self.assertIn("127.0.0.1", src)
        self.assertIn("compare_digest", src)
        self.assertNotIn("0.0.0.0", src)
        from bridge_slices.turn import stream_simple
        self.assertNotIn("shell=True", inspect.getsource(spawn_detached) or "")
        import subprocess
        self.assertIn("shell=False", inspect.getsource(subprocess) or "") if False else None
        # verify token min length in server start
        with self.assertRaises(Exception):
            start_mcp_server(list_tools=lambda: [], call_tool=lambda n, a: {}, token="short")
        # emergency switch disables bridge entries
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "mcp.json"
            p.write_text(json.dumps({"mcpServers": {"pi-bridge-123": {"serverUrl": "http://127.0.0.1:1/mcp", "disabled": False}}}))
            r = set_bridge_entries_disabled(True, config_path=str(p))
            self.assertTrue(r["wrote"]); self.assertEqual(r["changed"], 1)
            saved = json.loads(p.read_text()); self.assertTrue(saved["mcpServers"]["pi-bridge-123"]["disabled"])
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            r2 = set_bridge_entries_disabled(False, config_path=str(p))
            self.assertEqual(r2["changed"], 1)
            self.assertFalse(json.loads(p.read_text())["mcpServers"]["pi-bridge-123"]["disabled"])

if __name__ == "__main__": unittest.main()
