"""JSON-RPC MCP protocol handler (initialize, tools/list, tools/call)."""
from __future__ import annotations

import json
import logging
from typing import Any, Callable

SERVER_NAME = "pi-antigravity-bridge"
SERVER_VERSION = "1.23.3"
DEFAULT_PROTOCOL_VERSION = "2025-03-26"


def jsonrpc_result(msg_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def jsonrpc_error(msg_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": error}


def text_content(text: str, *, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


class McpProtocol:
    def __init__(self, *, list_tools: Callable[[], list[dict[str, Any]]],
                 call_tool: Callable[[str, dict[str, Any]], Any],
                 server_name: str = SERVER_NAME, server_version: str = SERVER_VERSION,
                 log: Callable[..., Any] | None = None) -> None:
        self._list_tools = list_tools
        self._call_tool = call_tool
        self.server_name = server_name
        self.server_version = server_version
        self._log = log or (lambda *a, **k: None)
        self.initialized = False

    def handle(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return jsonrpc_error(message.get("id") if isinstance(message, dict) else None,
                                 -32600, "Invalid Request")
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method == "initialize":
            version = params.get("protocolVersion")
            protocols = params.get("protocols") if isinstance(params.get("protocols"), list) else None
            negotiated = DEFAULT_PROTOCOL_VERSION
            if isinstance(version, str) and version in ("2024-11-05", "2025-03-26", "2025-06-18"):
                negotiated = version
            elif protocols and DEFAULT_PROTOCOL_VERSION in protocols:
                negotiated = DEFAULT_PROTOCOL_VERSION
            return jsonrpc_result(msg_id, {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.server_name, "version": self.server_version},
            })
        if method in ("notifications/initialized", "initialized"):
            self.initialized = True
            return None
        if method == "notifications/cancelled":
            return None
        if method == "ping":
            return jsonrpc_result(msg_id, {})
        if method == "tools/list":
            try:
                tools = self._list_tools() or []
            except Exception as exc:
                return jsonrpc_error(msg_id, -32603, "Failed to list tools", str(exc))
            return jsonrpc_result(msg_id, {"tools": tools})
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            if not isinstance(name, str) or not name:
                return jsonrpc_error(msg_id, -32602, "tools/call requires a tool name")
            try:
                known = {t.get("name") for t in (self._list_tools() or []) if isinstance(t, dict)}
                if known and name not in known:
                    return jsonrpc_result(msg_id, text_content(f"Unknown tool: {name}", is_error=True))
            except Exception:
                pass
            try:
                result = self._call_tool(name, arguments)
            except Exception as exc:
                self._log("mcp-tool-error", {"tool": name, "message": str(exc)})
                return jsonrpc_result(msg_id, text_content(str(exc) or "tool failed", is_error=True))
            if isinstance(result, str):
                result = text_content(result)
            if not isinstance(result, dict):
                result = text_content(json.dumps(result, ensure_ascii=False))
            return jsonrpc_result(msg_id, result)
        if msg_id is None:
            return None
        return jsonrpc_error(msg_id, -32601, f"Method not found: {method}")
