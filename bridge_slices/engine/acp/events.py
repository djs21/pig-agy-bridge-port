"""ACP `session/update` -> driver activity mapping (pure functions)."""
from __future__ import annotations

import re
from typing import Any

from bridge_slices.engine.stream_json.sanitizer import StreamSanitizer, sanitize_system_message

KNOWN_STOP_REASONS = {"end_turn", "cancelled", "max_tokens", "refusal", "max_turn_requests"}
FLIP_MIN_CHARS = 32
USAGE_KEY_RE = re.compile(r"usage|tokens?", re.IGNORECASE)


def _record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _string(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _chunk_text(content: Any) -> str:
    obj = _record(content)
    text = obj.get("text")
    return text if isinstance(text, str) else ""


def _content_diff(content: Any) -> dict[str, Any] | None:
    if not isinstance(content, list):
        return None
    for entry in content:
        item = _record(entry)
        if item.get("type") != "diff":
            continue
        path = _string(item.get("path"))
        new_text = item.get("newText")
        if not path or not isinstance(new_text, str):
            continue
        diff: dict[str, Any] = {"path": path, "newText": new_text}
        if isinstance(item.get("oldText"), str):
            diff["oldText"] = item["oldText"]
        return diff
    return None


def _content_text(content: Any) -> str | None:
    if not isinstance(content, list):
        return None
    parts = []
    for entry in content:
        item = _record(entry)
        inner = _record(item.get("content")) if item.get("content") is not None else item
        text = inner.get("text")
        if isinstance(text, str) and text:
            parts.append(text)
    return "\n".join(parts) if parts else None


def _raw_arguments(raw: Any) -> dict[str, Any]:
    rec = _record(raw)
    args = rec.get("arguments")
    return args if isinstance(args, dict) else rec


def _native_mcp(update: dict[str, Any]) -> dict[str, str] | None:
    name = _string(update.get("name")) or ""
    match = re.match(r"^mcp_(pi-bridge(?:-\d+)?)_(.+)$", name)
    if match:
        return {"server": match.group(1), "name": match.group(2)}
    return None


def _lean_mcp(update: dict[str, Any]) -> dict[str, Any] | None:
    if _string(update.get("name")) != "call_mcp_tool":
        return None
    raw = _record(update.get("rawInput"))
    server = _string(raw.get("ServerName"))
    name = _string(raw.get("ToolName"))
    if not server or not name:
        return None
    return {"server": server, "name": name, "args": _record(raw.get("Arguments"))}


def _meta_tool_name(meta: Any) -> str | None:
    mcp = _record(_record(meta).get("mcp"))
    return _string(mcp.get("tool"))


def _meta_server(meta: Any) -> str | None:
    mcp = _record(_record(meta).get("mcp"))
    return _string(mcp.get("server"))


def tool_name(title: Any, kind: Any) -> str:
    if isinstance(title, str):
        match = re.search(r"(?:Run|Running)\s+([A-Za-z_][\w.]*)", title, re.IGNORECASE)
        if match:
            return match.group(1)
    if isinstance(kind, str) and kind:
        return kind
    return "tool"


def map_update(update: Any) -> dict[str, Any] | None:
    if not isinstance(update, dict):
        return None
    kind = update.get("sessionUpdate")
    if not isinstance(kind, str):
        return None
    if kind == "agent_message_chunk":
        return {"kind": "text", "delta": _chunk_text(update.get("content"))}
    if kind == "agent_thought_chunk":
        return {"kind": "thought", "delta": _chunk_text(update.get("content"))}
    if kind == "user_message_chunk":
        return {"kind": "replay_user"}
    if kind == "usage_update":
        used = update.get("used")
        if isinstance(used, int) and not isinstance(used, bool) and used > 0:
            return {"kind": "usage", "used": used}
        return None
    if kind == "tool_call":
        ident = _string(update.get("toolCallId"))
        if not ident:
            return None
        native = _native_mcp(update)
        lean = _lean_mcp(update)
        name = _meta_tool_name(update.get("_meta"))
        if name is None and lean:
            name = lean["name"]
        if name is None and native:
            name = native["name"]
        if name is None:
            name = _string(update.get("name")) or tool_name(update.get("title"), update.get("kind"))
        server = _meta_server(update.get("_meta")) or (lean or {}).get("server") or (native or {}).get("server")
        result: dict[str, Any] = {
            "kind": "tool_start", "toolCallId": ident, "name": name,
            "args": (lean or {}).get("args") if lean else _raw_arguments(update.get("rawInput")),
        }
        if server:
            result["mcpServer"] = server
        diff = _content_diff(update.get("content"))
        if diff:
            result["diff"] = diff
        return result
    if kind == "tool_call_update":
        ident = _string(update.get("toolCallId"))
        if not ident:
            return None
        server = _meta_server(update.get("_meta")) or (_lean_mcp(update) or {}).get("server") or (_native_mcp(update) or {}).get("server")
        status = update.get("status")
        if status == "failed":
            raw = _string(update.get("rawOutput"))
            if raw and "approved but never executed" in raw:
                return None
            result: dict[str, Any] = {"kind": "tool_error", "toolCallId": ident, "message": raw or "tool failed"}
            if server:
                result["mcpServer"] = server
            return result
        if status == "completed":
            result = {"kind": "tool_done", "toolCallId": ident,
                      "output": _content_text(update.get("content")) or _string(update.get("rawOutput"))}
            if server:
                result["mcpServer"] = server
            diff = _content_diff(update.get("content"))
            if diff:
                result["diff"] = diff
            return result
        return None
    return None


def map_stop_reason(stop_reason: Any) -> dict[str, Any]:
    if stop_reason == "end_turn":
        return {"status": "OK", "aborted": False}
    if stop_reason == "cancelled":
        return {"status": "OK", "aborted": True}
    if stop_reason == "max_tokens":
        return {"status": "OK", "aborted": False, "error": "ACP: response hit the token cap"}
    if stop_reason == "refusal":
        return {"status": "ERROR", "aborted": False, "error": "ACP: the model refused the request"}
    if stop_reason == "max_turn_requests":
        return {"status": "ERROR", "aborted": False, "error": "ACP: turn exceeded the request limit"}
    return {"status": "OK", "aborted": False}


class TextAccumulator:
    def __init__(self) -> None:
        self._raw_acc = ""
        self._sanitized_acc = ""
        self._cumulative: bool | None = None
        self._sanitizer = StreamSanitizer()

    def append(self, delta: str) -> str | None:
        raw_emit: str | None = None
        if self._cumulative is None:
            self._cumulative = False
        elif (not self._cumulative and len(self._raw_acc) >= FLIP_MIN_CHARS
              and len(delta) > len(self._raw_acc) and delta.startswith(self._raw_acc)):
            self._cumulative = True
        if self._cumulative:
            if not delta.startswith(self._raw_acc):
                self._cumulative = False
                self._raw_acc += delta
                raw_emit = delta
            elif len(delta) <= len(self._raw_acc):
                return None
            else:
                raw_emit = delta[len(self._raw_acc):]
                self._raw_acc = delta
        else:
            self._raw_acc += delta
            raw_emit = delta
        if raw_emit is None:
            return None
        sanitized = self._sanitizer.push(raw_emit)
        if sanitized:
            self._sanitized_acc += sanitized
            return sanitized
        return None

    def flush(self) -> str | None:
        flushed = self._sanitizer.flush()
        if flushed:
            self._sanitized_acc += flushed
            return flushed
        return None

    @property
    def text(self) -> str:
        return self._sanitized_acc


def frame_carries_usage(value: Any, depth: int = 0) -> bool:
    if depth > 8 or not isinstance(value, (dict, list)):
        return False
    if isinstance(value, list):
        return any(frame_carries_usage(item, depth + 1) for item in value)
    for key, val in value.items():
        if USAGE_KEY_RE.search(str(key)) and isinstance(val, (int, float, dict)) and not isinstance(val, bool):
            return True
        if frame_carries_usage(val, depth + 1):
            return True
    return False
