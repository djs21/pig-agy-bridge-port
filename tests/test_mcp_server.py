from __future__ import annotations
import json, unittest, urllib.error, urllib.request
from bridge_slices.mcp.protocol import McpProtocol
from bridge_slices.mcp.server import MAX_REQUEST_BODY_BYTES, McpHttpServer, start_mcp_server


class ProtocolTest(unittest.TestCase):
    def test_initialize_list_call_and_errors(self):
        tools = [{"name": "bash", "description": "run", "inputSchema": {"type": "object"}}]
        calls = []
        p = McpProtocol(list_tools=lambda: tools, call_tool=lambda name, args: calls.append((name, args)) or f"ok:{name}")
        init = p.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
        self.assertEqual(init["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init["result"]["serverInfo"]["name"], "pi-antigravity-bridge")
        self.assertIsNone(p.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertTrue(p.initialized)
        self.assertIsNone(p.handle({"jsonrpc": "2.0", "method": "notifications/cancelled"}))
        self.assertEqual(p.handle({"jsonrpc": "2.0", "id": 2, "method": "ping"}), {"jsonrpc": "2.0", "id": 2, "result": {}})
        listed = p.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
        self.assertEqual(listed["result"]["tools"], tools)
        called = p.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "bash", "arguments": {"cmd": "ls"}}})
        self.assertEqual(called["result"], {"content": [{"type": "text", "text": "ok:bash"}], "isError": False})
        self.assertEqual(calls, [("bash", {"cmd": "ls"})])
        self.assertEqual(p.handle({"id": 5, "method": "ping"})["error"]["code"], -32600)
        self.assertEqual(p.handle({"jsonrpc": "2.0", "id": 6, "method": "nope"})["error"]["code"], -32601)
        self.assertEqual(p.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {}})["error"]["code"], -32602)
        err = p.handle({"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "bad"}})
        self.assertTrue(err["result"]["isError"])


class ServerTest(unittest.TestCase):
    def request(self, url, token, payload=None, method="POST", headers=None, token_header="x-bridge-token"):
        data = json.dumps(payload).encode() if payload is not None else None
        hdrs = {"Content-Type": "application/json", token_header: token}
        if headers is not None:
            hdrs = headers
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                return resp.status, json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as exc:
            body = exc.read()
            try:
                parsed = json.loads(body)
            except Exception:
                parsed = body
            return exc.code, parsed

    def test_loopback_auth_and_methods(self):
        handle = start_mcp_server(
            list_tools=lambda: [{"name": "echo", "description": "e", "inputSchema": {"type": "object"}}],
            call_tool=lambda name, args: {"content": [{"type": "text", "text": json.dumps(args)}], "isError": False},
            token="t" * 32)
        try:
            self.assertTrue(handle.url.startswith("http://127.0.0.1:"))
            status, body = self.request(handle.url, "wrong", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
            self.assertEqual(status, 401); self.assertEqual(body["error"]["code"], -32001)
            status, body = self.request(handle.url, handle.token, {"jsonrpc": "2.0", "id": 1, "method": "ping"})
            self.assertEqual(status, 200); self.assertEqual(body["result"], {})
            status, body = self.request(handle.url.replace("/mcp", "/other"), handle.token,
                                        {"jsonrpc": "2.0", "id": 1, "method": "ping"})
            self.assertEqual(status, 404)
            status, body = self.request(handle.url, handle.token, {"bad": 1})
            self.assertEqual(body["error"]["code"], -32600)
            status, body = self.request(handle.url, handle.token, None, method="GET")
            self.assertEqual(status, 405)
            status, body = self.request(handle.url, handle.token, None, method="OPTIONS")
            self.assertEqual(status, 204)
            # auth header name injectable
            h2 = start_mcp_server(list_tools=lambda: [], call_tool=lambda *a: "x",
                                  token="z" * 20, token_header="x-custom")
            try:
                st, _ = self.request(h2.url, "z" * 20, {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                     token_header="x-custom")
                self.assertEqual(st, 200)
            finally:
                h2.stop()
        finally:
            handle.stop()

    def test_body_limit_parse_error_batches_and_validation(self):
        handle = start_mcp_server(list_tools=lambda: [], call_tool=lambda *a: "x", token="a" * 20)
        try:
            req = urllib.request.Request(handle.url, data=b"{not json",
                                         headers={"Content-Type": "application/json", "x-bridge-token": "a" * 20},
                                         method="POST")
            try:
                urllib.request.urlopen(req, timeout=3)
                self.fail("expected 400")
            except urllib.error.HTTPError as exc:
                self.assertEqual(exc.code, 400)
                self.assertEqual(json.loads(exc.read())["error"]["code"], -32700)
            # batch returns array and notification-only returns 202
            batch = [{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                     {"jsonrpc": "2.0", "method": "notifications/initialized"}]
            status, body = self.request(handle.url, "a" * 20, batch)
            self.assertEqual(status, 200); self.assertEqual(len(body), 1)
            status, body = self.request(handle.url, "a" * 20, {"jsonrpc": "2.0", "method": "notifications/initialized"})
            self.assertEqual(status, 202)
            # oversized declared content length
            req = urllib.request.Request(handle.url, data=b"{}",
                                         headers={"Content-Type": "application/json", "x-bridge-token": "a" * 20,
                                                  "Content-Length": str(MAX_REQUEST_BODY_BYTES + 1)}, method="POST")
            try:
                urllib.request.urlopen(req, timeout=3)
                self.fail("expected 413")
            except urllib.error.HTTPError as exc:
                self.assertEqual(exc.code, 413)
            with self.assertRaises(ValueError):
                McpHttpServer(protocol=McpProtocol(list_tools=lambda: [], call_tool=lambda *a: "x"),
                              token="short")
            with self.assertRaises(ValueError):
                McpHttpServer(protocol=McpProtocol(list_tools=lambda: [], call_tool=lambda *a: "x"),
                              token="a" * 20, host="0.0.0.0")
        finally:
            handle.stop()


if __name__ == "__main__":
    unittest.main()
