"""Bridge between MCP parked HTTP calls and pi toolUse round-trips."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

from bridge_slices.turn.recovery import build_late_result_prompt, reroute_late_results
from bridge_slices.turn.roundtrip import ToolRoundTrips

POLL_TOOL = "bridge_poll_result"
STILL_RUNNING_PREFIX = "STILL RUNNING:"


def message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "\n".join(parts)


def deliver_tool_use(emitter: Any, call_id: str, name: str, arguments: dict[str, Any] | None = None) -> None:
    """Emit an assistant toolCall block to pi so its tool executes."""
    emitter.tool_use(call_id, name, arguments or {})


def finish_tool_use_stream(emitter: Any) -> None:
    """End the assistant stream with stopReason toolUse after emitting calls."""
    emitter.finish(stop_reason="toolUse")


def resolve_trailing_tool_results(round_trips: ToolRoundTrips, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Feed trailing toolResult messages into the round-trip store.

    Returns the list of resolved call descriptors. Matching uses the toolResult
    `toolCallId` when present; otherwise the oldest pending call is resolved.
    """
    resolved: list[dict[str, Any]] = []
    if not messages:
        return resolved
    # Collect the contiguous trailing toolResult run.
    trailing: list[dict[str, Any]] = []
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "toolResult":
            trailing.append(message)
        else:
            break
    for message in reversed(trailing):
        call_id = message.get("toolCallId") or message.get("tool_call_id")
        text = message_text(message.get("content"))
        is_error = bool(message.get("isError") or message.get("is_error"))
        if not isinstance(call_id, str) or not call_id:
            pending = round_trips.pending_ids
            if not pending:
                continue
            call_id = pending[0]
        entry = round_trips.get(call_id)
        if entry is not None and entry.escalated:
            delivered = round_trips.settle_escalated(call_id, text, is_error=is_error)
            if delivered:
                round_trips.mark_delivered(call_id)
            resolved.append({"callId": call_id, "name": entry.name, "escalated": True, "delivered": delivered})
            continue
        unparked = round_trips.unpark(call_id, text, is_error=is_error)
        resolved.append({"callId": call_id, "name": entry.name if entry else "tool",
                         "escalated": False, "delivered": unparked})
    return resolved


def park_bridge_call(round_trips: ToolRoundTrips, call_id: str, name: str,
                     args: dict[str, Any] | None = None) -> Any:
    return round_trips.park(call_id, name, kind="bridge", args=args)


def handle_poll_request(round_trips: ToolRoundTrips, call_id: str, *,
                        handoff_after: int = 3) -> dict[str, Any]:
    """Bridge poll result answer shape, counting still-running polls."""
    view = round_trips.poll(call_id)
    if view is None:
        return {"content": [{"type": "text", "text": f"Unknown callId: {call_id}"}], "isError": True}
    if view.state == "running":
        count = round_trips.note_still_running_poll(call_id)
        if count >= handoff_after:
            return {"content": [{"type": "text", "text": (
                f"STOP POLLING: call {call_id} is still running after {count} polls. End your turn; "
                "the result will be delivered as your next message.")}], "isError": False}
        return {"content": [{"type": "text", "text": f"{STILL_RUNNING_PREFIX} {call_id} (poll {count}, use {POLL_TOOL})"}],
                "isError": False}
    round_trips.mark_delivered(call_id)
    text = str(view.result or "")
    if view.is_error:
        return {"content": [{"type": "text", "text": f"ERROR: {text}"}], "isError": True}
    return {"content": [{"type": "text", "text": text or "(no output)"}], "isError": False}


def poll_catalog_def() -> dict[str, Any]:
    return {"name": POLL_TOOL, "description": "Poll a still-running Pi Bridge tool call by callId.",
            "inputSchema": {"type": "object", "properties": {"callId": {"type": "string"}},
                            "required": ["callId"]}}


def park_failure_prompt(round_trips: ToolRoundTrips, call_id: str, user_prompt: str | None = None) -> str | None:
    """Consume a failed park tombstone into a late-result prompt."""
    dead = round_trips.consume_dead(call_id)
    if not dead:
        return None
    return build_late_result_prompt([{"name": dead["name"], "reason": dead["reason"], "text": "", "isError": True}],
                                    user_prompt)


def deliver_late_results(round_trips: ToolRoundTrips, prompt: str | None = None) -> str | None:
    return reroute_late_results(round_trips, prompt)
