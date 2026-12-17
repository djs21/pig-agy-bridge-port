"""History sync state machine, checkpoint reconciliation and sync planning."""
from __future__ import annotations

import copy
import re
from typing import Any, Callable

from bridge_slices.session.history_projection import (history_checkpoint, matches_checkpoint,
                                               semantic_message_hash, serialize_history)

_HASH_RE = re.compile(r"^[a-f0-9]{64}$")


def _hash_value(v: Any) -> bool:
    return isinstance(v, str) and bool(_HASH_RE.match(v))


def _record(v: Any) -> bool:
    return isinstance(v, dict)


def _narrow_checkpoint(value: Any) -> dict[str, Any] | None:
    if not _record(value) or not isinstance(value.get("entryCount"), int) or isinstance(value.get("entryCount"), bool):
        return None
    if value["entryCount"] < 0 or not _hash_value(value.get("hash")):
        return None
    entry_id = value.get("entryId")
    if entry_id is not None and not isinstance(entry_id, str):
        return None
    out = {"entryCount": value["entryCount"], "hash": value["hash"]}
    if isinstance(entry_id, str):
        out["entryId"] = entry_id
    return out


def narrow_session_sync(value: Any) -> dict[str, Any] | None:
    if not _record(value) or value.get("version") != 1:
        return None
    epoch = value.get("epoch")
    result: dict[str, Any] = {"version": 1,
                              "epoch": epoch if isinstance(epoch, int) and not isinstance(epoch, bool) and epoch >= 0 else 0}
    malformed = False
    if "checkpoint" in value:
        cp = _narrow_checkpoint(value["checkpoint"])
        if cp is None:
            malformed = True
        else:
            result["checkpoint"] = cp
    if "expectedAssistantHash" in value:
        if _hash_value(value["expectedAssistantHash"]):
            result["expectedAssistantHash"] = value["expectedAssistantHash"]
        else:
            malformed = True
    if isinstance(value.get("invalidReason"), str):
        result["invalidReason"] = value["invalidReason"]
    if value.get("digestFallback") is True:
        result["digestFallback"] = True
    if "inFlight" in value:
        flight = value["inFlight"]
        if not _record(flight) or not isinstance(flight.get("turnId"), str) or not flight["turnId"] \
                or flight.get("submission") not in ("prepared", "dispatching"):
            malformed = True
        else:
            target = _narrow_checkpoint(flight.get("target"))
            base = _narrow_checkpoint(flight["base"]) if "base" in flight else None
            bad_hash = "expectedAssistantHash" in flight and not _hash_value(flight["expectedAssistantHash"])
            if target is None or ("base" in flight and base is None) or bad_hash:
                malformed = True
            else:
                entry = {"turnId": flight["turnId"], "target": target, "submission": flight["submission"]}
                if base:
                    entry["base"] = base
                if _hash_value(flight.get("expectedAssistantHash")):
                    entry["expectedAssistantHash"] = flight["expectedAssistantHash"]
                result["inFlight"] = entry
    if malformed:
        result["invalidReason"] = "invalid-sync-state"
    return result


def _absorb_assistant(projection: dict[str, Any], base: dict[str, Any] | None, expected: str | None):
    if not matches_checkpoint(projection, base):
        return None
    if not expected:
        return base
    entries = projection["entries"]
    count = base["entryCount"]
    entry = entries[count] if count < len(entries) else None
    if not entry or entry["role"] != "assistant" or entry["hash"] != expected:
        return None
    return history_checkpoint(projection, count + 1)


def reconcile_checkpoint(projection: dict[str, Any], state: dict[str, Any] | None):
    if not state or not matches_checkpoint(projection, state.get("checkpoint")):
        return None
    expected = state.get("expectedAssistantHash")
    base = state["checkpoint"]
    if not expected:
        return base
    entries = projection["entries"]
    count = base["entryCount"]
    entry = entries[count] if count < len(entries) else None
    if not entry or entry["role"] != "assistant" or entry["hash"] != expected:
        return base
    return history_checkpoint(projection, count + 1)


def _entry_text(entry: dict[str, Any]) -> str:
    return "".join(b["text"] for b in entry["content"] if b.get("type") == "text")


def _trailing_user_run_start(projection: dict[str, Any], options: dict[str, Any]) -> int:
    entries = projection["entries"]
    start = len(entries)
    is_backlog = options.get("isBacklogShape")
    for i in range(len(entries) - 1, -1, -1):
        entry = entries[i]
        if entry["role"] != "user":
            break
        if callable(is_backlog) and is_backlog(_entry_text(entry)):
            break
        start = i
    return start


def plan_history_sync(projection: dict[str, Any], state: dict[str, Any] | None = None,
                      options: dict[str, Any] | None = None) -> dict[str, Any]:
    options = options or {}
    checkpoint = reconcile_checkpoint(projection, state)
    kind, reason = "continue", "matching-prefix"
    if state and state.get("invalidReason"):
        kind, reason = "rebuild", state["invalidReason"]
    elif options.get("continuation") and state and state.get("inFlight"):
        flight = state["inFlight"]
        consumed = _absorb_assistant(projection, flight["target"], flight.get("expectedAssistantHash"))
        if not consumed:
            kind, reason = "rebuild", "changed-inflight-prefix"
        elif any(e["role"] == "user" for e in projection["entries"][consumed["entryCount"]:]):
            kind, reason = "rebuild", "new-user-during-turn"
        else:
            kind, reason = "resume", "live-tool-continuation"
    elif state and state.get("inFlight"):
        kind, reason = "rebuild", "unsettled-submission"
    elif not checkpoint:
        kind, reason = "rebuild", "changed-prefix" if state and state.get("checkpoint") else "missing-checkpoint"
    entries = projection["entries"]
    end = len(entries)
    current_start = _trailing_user_run_start(projection, options)
    prior_input = state.get("inFlight", {}).get("target") if state else None
    if matches_checkpoint(projection, prior_input):
        prior_boundary = prior_input["entryCount"]
    elif matches_checkpoint(projection, state.get("checkpoint") if state else None):
        prior_boundary = state["checkpoint"]["entryCount"]
    else:
        prior_boundary = 0
    if prior_boundary < end:
        current_start = max(current_start, prior_boundary)
    history_start = checkpoint["entryCount"] if kind == "continue" and checkpoint else 0
    history = [] if kind == "resume" else entries[history_start:current_start]
    current_user = [] if kind == "resume" else entries[current_start:]
    plan: dict[str, Any] = {
        "kind": kind, "reason": reason, "target": history_checkpoint(projection),
        "history": history, "currentUser": current_user,
        "historyImages": [img for e in history for img in e.get("images", [])],
    }
    if checkpoint:
        plan["checkpoint"] = checkpoint
    if history:
        plan["embeddedContext"] = serialize_history(history)
    return plan


class SessionSyncCoordinator:
    def __init__(self, state: dict[str, Any] | None = None) -> None:
        self._phase = "idle"
        self._state = narrow_session_sync(state) or {"version": 1, "epoch": 0}
        self._plan: dict[str, Any] | None = None

    @property
    def phase(self) -> str:
        return self._phase

    @property
    def snapshot(self) -> dict[str, Any]:
        return copy.deepcopy(self._state)

    def mark_digest_fallback(self) -> None:
        self._state["digestFallback"] = True

    def prepare(self, projection: dict[str, Any], options: dict[str, Any] | None = None) -> dict[str, Any]:
        options = options or {}
        if self._phase != "idle" and not (options.get("continuation") and self._phase == "running"):
            raise RuntimeError("Cannot synchronize while session is " + self._phase)
        self._plan = plan_history_sync(projection, self._state, options)
        self._phase = "syncing"
        return self._plan

    def bound(self, turn_id: str) -> None:
        if self._phase != "syncing" or not self._plan:
            raise RuntimeError("Synchronize before binding a turn")
        plan = self._plan
        continuing = plan["kind"] == "resume"
        in_flight = self._state.get("inFlight")
        if continuing and (not in_flight or in_flight.get("turnId") != turn_id):
            raise RuntimeError("Continuation belongs to another turn")
        base = in_flight.get("base") if continuing and in_flight else (
            plan.get("checkpoint") if plan["kind"] == "continue" else None)
        if plan["kind"] == "rebuild":
            self._state["epoch"] += 1
        new_state: dict[str, Any] = {"version": 1, "epoch": self._state["epoch"]}
        if self._state.get("digestFallback"):
            new_state["digestFallback"] = True
        if base:
            new_state["checkpoint"] = base
        flight: dict[str, Any] = {"turnId": turn_id, "target": plan["target"],
                                  "submission": "dispatching" if continuing else "prepared"}
        if base:
            flight["base"] = base
        new_state["inFlight"] = flight
        self._state = new_state
        self._phase = "running"
        self._plan = None

    def dispatching(self) -> None:
        if self._phase != "running" or not self._state.get("inFlight"):
            raise RuntimeError("No running turn to submit")
        self._state["inFlight"]["submission"] = "dispatching"

    def park(self, projection: dict[str, Any], assistant: dict[str, Any]) -> None:
        if self._phase != "running" or not self._state.get("inFlight"):
            raise RuntimeError("No running turn to park")
        self._state["inFlight"]["target"] = history_checkpoint(projection)
        self._state["inFlight"]["expectedAssistantHash"] = semantic_message_hash(assistant)

    def terminal(self, projection: dict[str, Any], assistant: dict[str, Any]) -> None:
        if self._phase != "running":
            raise RuntimeError("No running turn to settle")
        self._state["checkpoint"] = history_checkpoint(projection)
        self._state["expectedAssistantHash"] = semantic_message_hash(assistant)
        self._state.pop("inFlight", None)
        self._phase = "idle"

    @property
    def settleable(self) -> bool:
        return self._phase == "running"

    def draining(self) -> None:
        if self._phase not in ("running", "syncing"):
            raise RuntimeError("No active turn to cancel")
        self._phase = "draining"

    def invalidate(self, reason: str) -> None:
        self._state["invalidReason"] = reason
        self._state["epoch"] += 1
        self._phase = "idle"
        self._plan = None
