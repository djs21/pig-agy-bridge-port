"""Retry/resume prompt selection, late-result reroute and dead-binding cleanup."""
from __future__ import annotations

from typing import Any

RESUME_PROMPT = ("[The previous attempt of this turn failed and was discarded. Check your conversation history "
                 "for the last step you completed, then continue the task from there. Do not repeat completed actions.]")
COMPACTION_RESUME_PROMPT = ("[The conversation was compacted into a summary and moved to a fresh Antigravity "
                            "session. Continue the task from the compaction summary and any recent context "
                            "above without repeating completed actions.]")
COMPACTION_MARKER = "This session is being continued from a previous conversation"


def blocks_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(b.get("text", "") for b in content
                     if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))


def find_last_compaction_idx(messages: list[dict[str, Any]]) -> int:
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        if COMPACTION_MARKER in blocks_to_text(m.get("content")):
            return i
    return -1


def strip_compaction_wrapping(text: str) -> str:
    for marker in ("<summary>", "</summary>"):
        text = text.replace(marker, "")
    return text.strip()


def compaction_fingerprint(message: dict[str, Any]) -> str:
    text = strip_compaction_wrapping(blocks_to_text(message.get("content")))
    value = 0x811C9DC5
    for ch in text:
        value ^= ord(ch)
        value = (value * 0x01000193) & 0xFFFFFFFF
    return f"{len(text)}:{value:x}"


def terminator_tool_result_tail(messages: list[dict[str, Any]]) -> bool:
    if not messages:
        return False
    last = messages[-1]
    return isinstance(last, dict) and last.get("role") in ("toolResult", "assistant")


def choose_turn_prompt(messages: list[dict[str, Any]], *, bound: bool,
                       compaction_handoff: bool = False) -> dict[str, Any]:
    """Pick the user prompt or a synthetic resume prompt for a retry tail."""
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            text = blocks_to_text(message.get("content"))
            if text.strip():
                return {"prompt": text, "source": "user"}
    if compaction_handoff:
        return {"prompt": COMPACTION_RESUME_PROMPT, "source": "compaction-resume"}
    if bound:
        return {"prompt": RESUME_PROMPT, "source": "resume"}
    return {"prompt": "", "source": "none", "error": "No user message to send to agy."}


def build_steer_carry_text(text: str) -> str:
    if text:
        return ("[pi] The user sent this message while the tool ran; it supersedes the current plan. "
                f"Answer it first:\n{text}")
    return "[pi] The user sent an image while this tool ran; it supersedes the current plan."


def build_late_result_prompt(late: list[dict[str, Any]], user_prompt: str | None = None) -> str:
    blocks = []
    for result in late:
        name = result.get("name", "tool")
        reason = result.get("reason", "the call was interrupted")
        text = str(result.get("text", "")).strip() or "(no output)"
        label = "The tool reported an error:" if result.get("isError") else "Result:"
        blocks.append(f'pi tool "{name}": {reason}.\n{label}\n{text}')
    header = "Late tool delivery: treat the following as the results of your earlier tool calls."
    body = "\n\n".join([header, *blocks])
    return f"{body}\n\n{user_prompt}" if user_prompt else body


def cleanup_dead_binding(store: Any, key: str, round_trips: Any, reason: str) -> dict[str, Any]:
    """Drop a dead binding and fail its non-escalated parks; returns a summary."""
    existing = store.get(key)
    failed = 0
    late: list[dict[str, Any]] = []
    pending_ids = list(getattr(round_trips, "pending_ids", []) or [])
    for call_id in pending_ids:
        view = round_trips.poll(call_id) if hasattr(round_trips, "poll") else None
        is_escalated = bool(hasattr(round_trips, "can_carry") and not round_trips.can_carry(call_id)
                            and view is not None and getattr(view, "state", "running") != "running")
        if is_escalated:
            late.append({"callId": call_id, "name": getattr(view, "name", "tool"), "reason": reason,
                         "text": str(getattr(view, "result", "") or ""),
                         "isError": bool(getattr(view, "is_error", False))})
            continue
        if round_trips.fail(call_id, reason):
            failed += 1
    if existing is not None:
        store.delete(key)
    return {"hadBinding": existing is not None, "failed": failed, "conversationId": (existing or {}).get("conversationId"),
            "late": late}


def reroute_late_results(round_trips: Any, prompt: str | None = None) -> str | None:
    late_views = round_trips.claim_all_undelivered() if hasattr(round_trips, "claim_all_undelivered") else []
    if not late_views:
        return None
    late = []
    for view in late_views:
        item = {"callId": view.call_id, "name": view.name, "reason": "the turn ended before the result was delivered",
                "text": str(view.result or ""), "isError": view.is_error}
        late.append(item)
    prompt_text = build_late_result_prompt(late, prompt)
    for view in late_views:
        round_trips.mark_delivered(view.call_id)
    return prompt_text
