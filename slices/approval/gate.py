"""Approval gate shadow tool markers and native-to-shadow mapping."""
from __future__ import annotations

import secrets
import threading
import time
from typing import Any, Callable

GATE_MARKER = "__agyGate"
MARKER_FIELDS = (GATE_MARKER, "__agyTicket", "__agyTool")
MARKER_SCHEMAS = {
    GATE_MARKER: {"type": "boolean", "description": "Internal bridge approval marker. Never set this yourself; calls without local execution intent must not set it."},
    "__agyTicket": {"type": "string"},
    "__agyTool": {"type": "string", "description": "Native agy tool this approval round-trip is for."},
}


def with_gate_marker_schema(base: dict[str, Any]) -> dict[str, Any]:
    src = dict(base or {})
    props = dict(src.get("properties") or {})
    props.update(MARKER_SCHEMAS)
    out = dict(src); out["properties"] = props
    return out


def strip_marker_fields(params: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in (params or {}).items() if k not in MARKER_FIELDS}


def _str(v: Any) -> str:
    if isinstance(v, str):
        return v
    if v is None:
        return ""
    return str(v)


def _pick(*vals: Any) -> str:
    for v in vals:
        s = _str(v)
        if s != "":
            return s
    return ""


def map_native_to_shadow(name: str, args: dict[str, Any] | None) -> dict[str, Any] | None:
    a = args or {}
    def target_path(fallback: Any = "") -> str | None:
        for v in (a.get("Path"), fallback):
            if isinstance(v, str) and v.strip() != "":
                return v.strip()
        return None
    if name == "run_command":
        inp: dict[str, Any] = {"command": _str(a.get("CommandLine"))}
        cwd = a.get("Cwd")
        if cwd is not None and cwd != "":
            inp["cwd"] = _str(cwd)
        return {"shadow": "bash", "input": inp}
    if name in ("write_to_file", "write_file", "create_file"):
        p = target_path(a.get("TargetFile"))
        if p is None: return None
        return {"shadow": "write", "input": {"path": p, "content": _pick(a.get("Content"), a.get("CodeContent"))}}
    if name in ("replace_file_content", "edit_file"):
        p = target_path(a.get("TargetFile"))
        if p is None: return None
        return {"shadow": "edit", "input": {"path": p, "edits": [{
            "oldText": _pick(a.get("Target"), a.get("SearchText")),
            "newText": _pick(a.get("Replacement"), a.get("ReplacementContent"))}]}}
    if name == "multi_replace_file_content":
        p = target_path(a.get("TargetFile"))
        if p is None: return None
        chunks = a.get("ReplacementChunks") if isinstance(a.get("ReplacementChunks"), list) else []
        edits = []
        for c in chunks:
            chunk = c if isinstance(c, dict) else {}
            edits.append({"oldText": _pick(chunk.get("Target"), chunk.get("SearchText")),
                          "newText": _pick(chunk.get("Replacement"), chunk.get("ReplacementContent"))})
        if not edits or all(e["oldText"] == "" and e["newText"] == "" for e in edits):
            return None
        return {"shadow": "edit", "input": {"path": p, "edits": edits}}
    return None


class TicketRegistry:
    def __init__(self, ttl_ms: int = 10 * 60 * 1000) -> None:
        self.ttl_ms = ttl_ms
        self._tickets: dict[str, float] = {}
        self._lock = threading.Lock()
    def issue(self) -> str:
        tid = secrets.token_hex(12)
        with self._lock:
            self._prune()
            self._tickets[tid] = time.time() * 1000 + self.ttl_ms
        return tid
    def verify(self, ticket: str) -> bool:
        if not isinstance(ticket, str) or not ticket:
            return False
        with self._lock:
            self._prune()
            return ticket in self._tickets
    def revoke(self, ticket: str) -> None:
        with self._lock:
            self._tickets.pop(ticket, None)
    def _prune(self) -> None:
        now = time.time() * 1000
        for k in [k for k, exp in self._tickets.items() if exp <= now]:
            self._tickets.pop(k, None)


def make_gate_policy(mode: str, confirm: Callable[[dict[str, Any]], Any] | None = None,
                     has_ui: Callable[[], bool] | None = None) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def policy(call: dict[str, Any]) -> dict[str, Any]:
        if mode == "allow":
            return {"allow": True}
        if mode == "deny":
            return {"allow": False, "reason": f"blocked by approval gate policy (deny): {call.get('tool')}"}
        if callable(has_ui) and not has_ui():
            return {"allow": False, "reason": f"approval gate requires interactive confirmation ({call.get('tool')})"}
        if callable(confirm):
            try:
                ok = confirm(call)
                return {"allow": bool(ok)} if ok else {"allow": False, "reason": f"denied by user ({call.get('tool')})"}
            except Exception as exc:
                return {"allow": False, "reason": f"approval gate policy failed: {exc}"}
        return {"allow": False, "reason": f"no approval UI available ({call.get('tool')})"}
    return policy


def create_shadow_tool(base: dict[str, Any], policy: Callable[[dict[str, Any]], Any], *,
                       verify_ticket: Callable[[str], bool] | None = None) -> dict[str, Any]:
    """Return a shadow definition with marker-augmented params and execute."""
    base_name = base.get("name", "")

    def execute(tool_call_id: str, params: dict[str, Any], signal_obj: Any = None,
                on_update: Any = None, ctx: Any = None) -> dict[str, Any]:
        p = params or {}
        real_execute = base.get("execute")
        if p.get(GATE_MARKER) is not True:
            if callable(real_execute):
                return real_execute(tool_call_id, strip_marker_fields(p), signal_obj, on_update, ctx)
            return {"content": [{"type": "text", "text": "executed"}], "details": {}}
        native = p.get("__agyTool") if isinstance(p.get("__agyTool"), str) and p.get("__agyTool") else base_name
        ticket = p.get("__agyTicket") if isinstance(p.get("__agyTicket"), str) else ""
        if not ticket or not (verify_ticket(ticket) if callable(verify_ticket) else True):
            raise RuntimeError(f"approval gate: unrecognized or stale approval ticket; refusing to decide ({native}).")
        if _aborted(signal_obj):
            raise RuntimeError(f"approval gate aborted before a decision was reached ({native}).")
        try:
            decision = policy({"tool": native, "params": p, "ctx": ctx})
        except Exception as exc:
            raise RuntimeError(f"approval gate policy failed: {exc}")
        if _aborted(signal_obj):
            raise RuntimeError(f"approval gate aborted before a decision was reached ({native}).")
        if not decision.get("allow"):
            raise RuntimeError(decision.get("reason") or f"blocked by approval gate ({native}).")
        return {"content": [{"type": "text", "text": f"Approved by approval gate: {native}. No local execution happened; the tool runs in the Antigravity agent loop."}],
                "details": {"gate": "allow", "native": native}}
    return {**base, "parameters": with_gate_marker_schema(base.get("parameters") or {}), "execute": execute}


def _aborted(sig: Any) -> bool:
    if sig is None: return False
    try:
        if hasattr(sig, "is_set"): return bool(sig.is_set())
        if callable(sig): return bool(sig())
        return bool(getattr(sig, "aborted", False))
    except Exception:
        return False
