"""Permission request policy and parked human-dialog answers."""
from __future__ import annotations

import threading
from typing import Any, Callable

from bridge_kernel.redact import redact_text

PERMISSION_PARK_MS = 480_000


def permission_tool_identity(params: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    tc = params.get("toolCall") if isinstance(params, dict) else None
    if isinstance(tc, dict):
        out["fields"] = list(tc.keys())
        if isinstance(tc.get("kind"), str):
            out["kind"] = tc["kind"]
        if isinstance(tc.get("title"), str):
            out["title"] = redact_text(tc["title"])[:200]
        if isinstance(tc.get("toolCallId"), str):
            out["toolCallId"] = tc["toolCallId"]
    return out


def answer_permission(conn: Any, params: dict[str, Any]) -> dict[str, Any]:
    options = params.get("options") if isinstance(params.get("options"), list) else []
    allow = next((o for o in options if isinstance(o, dict) and isinstance(o.get("kind"), str)
                  and o["kind"].startswith("allow")), None)
    reject = next((o for o in options if isinstance(o, dict) and isinstance(o.get("kind"), str)
                   and o["kind"].startswith("reject")), None)
    deny_id = reject.get("optionId") if reject else None
    policy_fn = conn.opts.get("permissions")
    try:
        policy = policy_fn() if callable(policy_fn) else (policy_fn or "deny")
    except Exception:
        policy = "deny"
    if policy == "auto":
        chosen = (allow or (options[0] if options else {}) or {}).get("optionId")
        conn.log("permission", {"optionId": chosen, "policy": policy,
                                "tool": permission_tool_identity(params)})
        return {"outcome": {"outcome": "selected", "optionId": chosen}}
    handler = conn.opts.get("onPermissionRequest")
    if not callable(handler):
        conn.log("permission", {"optionId": deny_id, "policy": policy,
                                "tool": permission_tool_identity(params)})
        if deny_id is not None:
            return {"outcome": {"outcome": "selected", "optionId": deny_id}}
        return {"outcome": {"outcome": "cancelled"}}
    tc = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
    mem_key = f"{tc.get('kind') or ''}|{tc.get('title')}" if tc.get("title") else None
    remembered = conn._permission_memory.get(mem_key) if mem_key is not None else None
    if remembered is not None and any(isinstance(o, dict) and o.get("optionId") == remembered for o in options):
        conn.log("permission", {"optionId": remembered, "policy": "memory",
                                "tool": permission_tool_identity(params)})
        return {"outcome": {"outcome": "selected", "optionId": remembered}}
    park_ms = conn.opts.get("permissionParkMs", PERMISSION_PARK_MS)
    box: dict[str, Any] = {"settled": False, "result": None, "event": threading.Event()}

    def settle(option_id: Any, why: str) -> None:
        if box["settled"]:
            return
        box["settled"] = True
        conn._permission_pending.discard(cancel)
        conn.log("permission", {"optionId": option_id, "policy": why,
                                "tool": permission_tool_identity(params)})
        box["result"] = ({"outcome": {"outcome": "selected", "optionId": option_id}}
                         if option_id is not None else {"outcome": {"outcome": "cancelled"}})
        box["event"].set()

    def cancel() -> None:
        settle(None, "cancel")

    def run_handler() -> None:
        try:
            picked = handler(params)
            chosen = next((o for o in options if isinstance(o, dict) and o.get("optionId") == picked), None)
            if not chosen or not chosen.get("optionId"):
                settle(deny_id, "dialog-deny")
                return
            if chosen.get("kind") in ("allow_always", "reject_always") and mem_key is not None:
                conn._permission_memory[mem_key] = chosen["optionId"]
            settle(chosen["optionId"], "dialog")
        except Exception as exc:
            conn.log("permission-error", {"message": redact_text(str(exc))})
            settle(deny_id, "dialog-error")

    conn._permission_pending.add(cancel)
    threading.Thread(target=run_handler, daemon=True).start()
    if not box["event"].wait(park_ms / 1000.0):
        conn.log("permission-timeout", {"parkMs": park_ms})
        settle(deny_id, "dialog-deny")
    return box["result"]
