"""Thread-safe newline-delimited JSON-RPC 2.0 session over stdio."""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable

from bridge_slices.engine.frame_guard import MAX_FRAME_BYTES, is_known_noise_line, strip_glued_noise


class JsonRpcError(Exception):
    pass


class JsonRpcTimeoutError(JsonRpcError):
    def __init__(self, method: str, timeout_ms: int, message: str | None = None) -> None:
        super().__init__(message or f"ACP request timed out after {timeout_ms}ms: {method}")
        self.method = method
        self.timeout_ms = timeout_ms


class JsonRpcResponseError(JsonRpcError):
    def __init__(self, error: dict[str, Any]) -> None:
        super().__init__(str(error.get("message", "JSON-RPC error")))
        self.code = error.get("code", -32603)
        self.data = error.get("data")


class JsonRpcSession:
    def __init__(self, send: Callable[[str], None], *,
                 on_request: Callable[[str, Any], Any] | None = None,
                 on_notification: Callable[[str, Any], None] | None = None,
                 on_parse_error: Callable[[str], None] | None = None,
                 on_overflow: Callable[[str], None] | None = None,
                 default_timeout_ms: int = 0) -> None:
        self._send = send
        self._on_request = on_request
        self._on_notification = on_notification
        self._on_parse_error = on_parse_error
        self._on_overflow = on_overflow
        self._default_timeout_ms = default_timeout_ms
        self._lock = threading.Condition()
        self._pending: dict[int, dict[str, Any]] = {}
        self._next_id = 1
        self._aborted = False
        self._overflowed = False
        self._line_buf = ""
        self.parse_errors = 0

    def feed(self, chunk: str) -> None:
        with self._lock:
            if self._overflowed:
                return
            self._line_buf += chunk
            if len(self._line_buf) > MAX_FRAME_BYTES:
                detail = f"{len(self._line_buf)} bytes buffered with no newline (cap {MAX_FRAME_BYTES})"
                self._overflowed = True
                self._line_buf = ""
                overflow = True
            else:
                overflow = False
        if overflow:
            self.abort_all(f"stdout frame overflow: {detail}")
            if self._on_overflow:
                self._on_overflow(detail)
            return
        with self._lock:
            lines = self._line_buf.split("\n")
            self._line_buf = lines.pop() if lines else ""
        for raw in lines:
            line = raw.strip()
            if not line or is_known_noise_line(line):
                continue
            msg = self._parse(line)
            if msg is None:
                continue
            self._handle_message(msg)

    def _parse(self, line: str) -> dict[str, Any] | None:
        try:
            msg = json.loads(line)
            if isinstance(msg, dict):
                return msg
        except ValueError:
            pass
        repaired = strip_glued_noise(line)
        if repaired:
            try:
                msg = json.loads(repaired)
                if isinstance(msg, dict):
                    return msg
            except ValueError:
                pass
        with self._lock:
            self.parse_errors += 1
        if self._on_parse_error:
            self._on_parse_error(line[:200])
        return None

    def _handle_message(self, msg: dict[str, Any]) -> None:
        msg_id = msg.get("id")
        method = msg.get("method")
        if method is None and msg_id is not None:
            try:
                ident = int(msg_id)
            except (TypeError, ValueError):
                return
            with self._lock:
                pending = self._pending.pop(ident, None)
                if pending is not None:
                    self._lock.notify_all()
            if pending is None:
                return
            if msg.get("error") is not None:
                error = msg["error"] if isinstance(msg["error"], dict) else {"code": -32603, "message": str(msg["error"])}
                pending["error"] = JsonRpcResponseError(error)
            else:
                pending["result"] = msg.get("result")
            pending["event"].set()
            return
        if method is None:
            return
        if msg_id is not None:
            threading.Thread(target=self._answer_request, args=(msg_id, method, msg.get("params")),
                             daemon=True).start()
            return
        if self._on_notification:
            self._on_notification(method, msg.get("params"))

    def _answer_request(self, req_id: Any, method: str, params: Any) -> None:
        if self._on_request is None:
            self._send_error(req_id, -32601, f"client does not support method: {method}")
            return
        try:
            result = self._on_request(method, params)
        except Exception as exc:
            self._send_error(req_id, -32000, str(exc))
            return
        if not self.is_aborted():
            self._send(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result if result is not None else {}}))

    def _send_error(self, req_id: Any, code: int, message: str) -> None:
        if not self.is_aborted():
            self._send(json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}))

    def request(self, method: str, params: Any = None, timeout_ms: int | None = None) -> Any:
        timeout = self._default_timeout_ms if timeout_ms is None else timeout_ms
        with self._lock:
            if self._aborted:
                raise JsonRpcError("connection aborted")
            ident = self._next_id
            self._next_id += 1
            entry = {"event": threading.Event(), "method": method, "result": None, "error": None}
            self._pending[ident] = entry
        frame = json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params if params is not None else {}})
        self._send(frame)
        if not entry["event"].wait(timeout / 1000.0 if timeout and timeout > 0 else None):
            with self._lock:
                self._pending.pop(ident, None)
            raise JsonRpcTimeoutError(method, int(timeout or 0))
        if entry["error"] is not None:
            raise entry["error"]
        return entry["result"]

    def notify(self, method: str, params: Any = None) -> None:
        if self.is_aborted():
            return
        self._send(json.dumps({"jsonrpc": "2.0", "method": method, "params": params if params is not None else {}}))

    def abort_all(self, reason: str) -> None:
        with self._lock:
            self._aborted = True
            for ident, pending in list(self._pending.items()):
                pending["error"] = JsonRpcError(f"{reason} (request: {pending['method']})")
                pending["event"].set()
                self._pending.pop(ident, None)
            self._lock.notify_all()

    def is_aborted(self) -> bool:
        with self._lock:
            return self._aborted

    @property
    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)
