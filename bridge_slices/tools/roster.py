"""In-memory subagent roster folded from driver activities."""
from __future__ import annotations

import re
import time
from typing import Any

SPAWN_TOOLS = {"invoke_subagent", "run_subagent", "browser_subagent"}
MESSAGE_TOOLS = {"send_message"}
MANAGE_TOOLS = {"manage_subagents"}
NAME_ARG_RE = re.compile(r"^(name|subagent|subagent_name|agent|agent_name|type|recipient|role|to)$", re.I)
ACTION_ARG_RE = re.compile(r"^(action|command|operation|op)$", re.I)
DETAIL_MAX = 120
EXECUTOR_NOTICE_RE = re.compile(r"^\s*⚠\s*(?:agent executor error:|[A-Z][A-Z_]+ \(code \d{3}\):)")
EXECUTOR_NOTICE_MAX_CHARS = 500


def _truncate(v: str) -> str:
    return v if len(v) <= DETAIL_MAX else v[:DETAIL_MAX] + "…"


def _name_from_args(args: dict[str, Any]) -> str:
    for k, v in (args or {}).items():
        if NAME_ARG_RE.match(str(k)) and isinstance(v, str) and v.strip():
            return _truncate(v.strip())
    return "subagent"


def _detail_from_args(args: dict[str, Any]) -> str:
    for k, v in (args or {}).items():
        if not NAME_ARG_RE.match(str(k)) and isinstance(v, str) and v.strip():
            return _truncate(v.strip())
    return ""


def _extract_spawns(args: dict[str, Any]) -> list[dict[str, str]]:
    raw = (args or {}).get("Subagents", (args or {}).get("subagents"))
    if isinstance(raw, list) and raw:
        out = []
        for item in raw:
            if isinstance(item, dict):
                name = _pick_str(item, "Role", "role", "TypeName", "type_name", "name") or "subagent"
                detail = _pick_str(item, "Prompt", "prompt", "task") or ""
                out.append({"name": _truncate(name), "detail": _truncate(detail)})
        if out:
            return out
    return [{"name": _name_from_args(args), "detail": _detail_from_args(args)}]


def _pick_str(d: dict[str, Any], *keys: str) -> str | None:
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _manage_kill(args: dict[str, Any]) -> bool:
    for k, v in (args or {}).items():
        if ACTION_ARG_RE.match(str(k)) and isinstance(v, str) and re.search(r"kill|stop|terminate|cancel", v, re.I):
            return True
    return False


class SubagentRoster:
    def __init__(self) -> None:
        self._entries: dict[str, dict[str, Any]] = {}
        self._seq = 0

    def _key_for(self, activity: dict[str, Any]) -> str:
        if activity.get("toolCallId") is not None:
            return f"t:{activity['toolCallId']}"
        if activity.get("stepId") is not None:
            return f"s:{activity['stepId']}"
        k = f"n:{self._seq}"; self._seq += 1; return k

    def _entries_for(self, activity: dict[str, Any]) -> list[dict[str, Any]]:
        if activity.get("toolCallId") is not None:
            base = f"t:{activity['toolCallId']}"
        elif activity.get("stepId") is not None:
            base = f"s:{activity['stepId']}"
        else:
            base = None
        if base is not None:
            return [v for k, v in self._entries.items() if k == base or k.startswith(base + ":")]
        return [v for v in self._entries.values() if v["status"] == "running"][:1]

    def fold(self, activity: dict[str, Any]) -> None:
        try:
            self._fold(activity)
        except Exception:
            pass

    def _fold(self, activity: dict[str, Any]) -> None:
        typ = activity.get("type") or activity.get("kind")
        if typ == "tool_start":
            name = activity.get("name")
            args = activity.get("args") if isinstance(activity.get("args"), dict) else (
                activity.get("payload") if isinstance(activity.get("payload"), dict) else {})
            if name in SPAWN_TOOLS:
                base = self._key_for(activity)
                spawns = _extract_spawns(args)
                now = int(time.time() * 1000)
                for i, sp in enumerate(spawns):
                    key = base if len(spawns) == 1 else f"{base}:{i}"
                    self._entries[key] = {"key": key, "name": sp["name"], "status": "running",
                                          "spawnedAtMs": now, "lastActivityMs": now, "messages": 0, "detail": sp["detail"]}
                return
            if name in MESSAGE_TOOLS:
                entry = self._by_name(_name_from_args(args))
                if entry:
                    entry["messages"] += 1; entry["lastActivityMs"] = int(time.time() * 1000)
                return
            if name in MANAGE_TOOLS and _manage_kill(args):
                now = int(time.time() * 1000)
                for entry in self._entries.values():
                    if entry["status"] == "running":
                        entry["status"] = "killed"; entry["lastActivityMs"] = now
            return
        if typ in ("tool_done", "tool_error"):
            entries = self._entries_for(activity)
            if not entries: return
            now = int(time.time() * 1000)
            for e in entries:
                e["lastActivityMs"] = now
                if typ == "tool_error":
                    e["status"] = "error"
                    e["error"] = _truncate(str(activity.get("message", "") or ""))
                elif e["status"] == "running":
                    e["status"] = "done"

    def _by_name(self, name: str) -> dict[str, Any] | None:
        for e in self._entries.values():
            if e["name"] == name:
                return e
        return None

    def snapshot(self) -> list[dict[str, Any]]:
        return [dict(e) for e in self._entries.values()]

    def running_count(self) -> int:
        return sum(1 for e in self._entries.values() if e["status"] == "running")


def format_subagent_roster(entries: list[dict[str, Any]], *, now_ms: int | None = None) -> str:
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    running = sum(1 for e in entries if e["status"] == "running")
    lines = [f"antigravity subagents: {len(entries)} tracked, {running} running"]
    for e in entries:
        secs = max(0, round((now - e.get("spawnedAtMs", now)) / 1000))
        dur = f"{secs // 60}m{secs % 60:02d}s" if secs >= 60 else f"{secs}s"
        parts = [f"{e['name']} · {e['status']} · {dur}"]
        if e.get("messages", 0) > 0: parts.append(f"{e['messages']} msg")
        if e.get("detail"): parts.append(e["detail"])
        if e.get("error"): parts.append(f"error: {e['error']}")
        lines.append("- " + " · ".join(parts))
    return "\n".join(lines)


def detect_executor_notice(response: str) -> bool:
    trimmed = (response or "").strip()
    if not trimmed or len(trimmed) > EXECUTOR_NOTICE_MAX_CHARS:
        return False
    return bool(EXECUTOR_NOTICE_RE.match(trimmed))


def executor_error_message() -> str:
    return "agy server error: Antigravity backend failed transiently"
