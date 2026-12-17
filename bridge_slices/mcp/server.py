"""Local HTTP loopback MCP server authenticated by a per-session token."""
from __future__ import annotations

import hmac
import json
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from bridge_slices.mcp.protocol import McpProtocol, jsonrpc_error

MAX_REQUEST_BODY_BYTES = 4 * 1024 * 1024
TOKEN_HEADER = "x-bridge-token"
MCP_PATH = "/mcp"


@dataclass
class McpServerHandle:
    host: str
    port: int
    token: str
    token_header: str
    url: str
    server: Any
    thread: threading.Thread

    def stop(self) -> None:
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            self.server.server_close()
        except Exception:
            pass
        if self.thread.is_alive():
            self.thread.join(timeout=3)


def _make_handler(token: str, token_header: str, protocol: McpProtocol):
    class Handler(BaseHTTPRequestHandler):
        server_version = "pi-antigravity-bridge-mcp"

        def log_message(self, fmt: str, *args: Any) -> None:
            proto_log("http-log", {"line": fmt % args})

        def _send_json(self, status: int, payload: Any, *, close: bool = False) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if close:
                self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

        def _authorized(self) -> bool:
            supplied = self.headers.get(token_header) or self.headers.get(token_header.lower())
            if not isinstance(supplied, str) or not supplied:
                return False
            return hmac.compare_digest(supplied.encode("utf-8"), token.encode("utf-8"))

        def _path_ok(self) -> bool:
            path = self.path.split("?", 1)[0]
            return path == MCP_PATH

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            if not self._authorized():
                self._send_json(401, {"error": "unauthorized"})
                return
            if not self._path_ok():
                self._send_json(404, {"error": "not found"})
                return
            self._send_json(405, {"error": "POST required"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorized():
                self._send_json(401, jsonrpc_error(None, -32001, "Unauthorized"))
                return
            if not self._path_ok():
                self._send_json(404, jsonrpc_error(None, -32600, "Not found"))
                return
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype and ctype not in ("application/json", "application/json-rpc"):
                self._send_json(415, jsonrpc_error(None, -32600, "Unsupported Content-Type"))
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, jsonrpc_error(None, -32600, "Invalid Content-Length"))
                return
            if length < 0:
                self._send_json(400, jsonrpc_error(None, -32600, "Invalid Content-Length"))
                return
            if length > MAX_REQUEST_BODY_BYTES:
                self._send_json(413, jsonrpc_error(None, -32600, "Request body too large"), close=True)
                return
            raw = self.rfile.read(length) if length else b""
            try:
                message = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._send_json(400, jsonrpc_error(None, -32700, "Parse error"))
                return
            if isinstance(message, list):
                responses = [r for r in (protocol.handle(item) for item in message) if r is not None]
                if not responses:
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._send_json(200, responses)
                return
            response = protocol.handle(message)
            if response is None:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self._send_json(200, response)
    proto_log = protocol._log
    return Handler


class McpHttpServer:
    def __init__(self, *, protocol: McpProtocol, token: str, host: str = "127.0.0.1",
                 port: int = 0, token_header: str = TOKEN_HEADER) -> None:
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("MCP server binds loopback only")
        if not isinstance(token, str) or len(token) < 16:
            raise ValueError("MCP token must be at least 16 characters")
        self.protocol = protocol
        self.token = token
        self.host = host
        self.port = port
        self.token_header = token_header

    def start(self) -> McpServerHandle:
        handler = _make_handler(self.token, self.token_header, self.protocol)
        server = ThreadingHTTPServer((self.host, self.port), handler)
        server.daemon_threads = True
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        return McpServerHandle(host=self.host, port=port, token=self.token,
                               token_header=self.token_header,
                               url=f"http://{self.host}:{port}{MCP_PATH}", server=server, thread=thread)


def start_mcp_server(*, list_tools: Callable[[], list[dict[str, Any]]],
                     call_tool: Callable[[str, dict[str, Any]], Any],
                     token: str, port: int = 0, token_header: str = TOKEN_HEADER,
                     log: Callable[..., Any] | None = None) -> McpServerHandle:
    protocol = McpProtocol(list_tools=list_tools, call_tool=call_tool, log=log)
    return McpHttpServer(protocol=protocol, token=token, port=port, token_header=token_header).start()
