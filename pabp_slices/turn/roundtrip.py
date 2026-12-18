"""Parked tool round-trip store between MCP requests and provider toolUse."""
from __future__ import annotations

import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Callable

MAX_PARK_TOMBSTONES = 64
DEFAULT_PARK_TIMEOUT_MS = 30 * 60 * 1000


@dataclass
class PendingRoundTrip:
    call_id: str
    kind: str
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    future: Future = field(default_factory=Future)
    started_at: float = field(default_factory=time.time)
    timeout_ms: int = DEFAULT_PARK_TIMEOUT_MS
    escalated: bool = False
    escalate_after_ms: int | None = None
    state: str = "running"
    result: Any = None
    is_error: bool = False
    delivered: bool = False
    claimed: bool = False
    poll_count: int = 0
    conversation_id: str | None = None
    native_name: str | None = None


@dataclass
class PollView:
    call_id: str
    name: str
    state: str
    result: Any = None
    is_error: bool = False
    delivered: bool = False
    claimed: bool = False
    poll_count: int = 0
    conversation_id: str | None = None
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {"callId": self.call_id, "name": self.name, "state": self.state,
                "result": self.result, "isError": self.is_error, "delivered": self.delivered,
                "pollCount": self.poll_count, "conversationId": self.conversation_id}


class ToolRoundTrips:
    """Registry of pending/settled tool calls parked on the provider turn."""

    def __init__(self, *, park_timeout_ms: int = DEFAULT_PARK_TIMEOUT_MS,
                 escalate_after_ms: int | Callable[[str], int] | None = None,
                 log: Callable[..., Any] | None = None,
                 on_change: Callable[[str, dict[str, Any]], None] | None = None) -> None:
        self._lock = threading.RLock()
        self._pending: dict[str, PendingRoundTrip] = {}
        self._settled: dict[str, PollView] = {}
        self._dead: dict[str, dict[str, str]] = {}
        self._park_timeout_ms = park_timeout_ms
        self._escalate_after_ms = escalate_after_ms
        self._log = log or (lambda *a, **k: None)
        self._on_change = on_change

    def _emit(self, event: str, data: dict[str, Any]) -> None:
        if callable(self._on_change):
            try:
                self._on_change(event, data)
            except Exception:
                pass

    def _resolve_escalate_ms(self, name: str) -> int | None:
        value = self._escalate_after_ms
        try:
            resolved = value(name) if callable(value) else value
        except Exception:
            resolved = None
        if isinstance(resolved, (int, float)) and resolved > 0:
            return int(resolved)
        return None

    def park(self, call_id: str, name: str, *, kind: str = "bridge", args: dict[str, Any] | None = None,
             timeout_ms: int | None = None, escalate_after_ms: int | Callable[[str], int] | None = None,
             on_timeout: Callable[[], None] | None = None,
             native_name: str | None = None) -> PendingRoundTrip:
        timeout = self._park_timeout_ms if timeout_ms is None else int(timeout_ms)
        entry = PendingRoundTrip(call_id=call_id, kind=kind, name=name, args=dict(args or {}),
                                 timeout_ms=timeout, native_name=native_name)
        if escalate_after_ms is not None:
            self._escalate_after_ms = escalate_after_ms
        entry.escalate_after_ms = self._resolve_escalate_ms(name) if kind == "bridge" else None
        timer: threading.Timer | None = None

        def expire() -> None:
            self.fail(call_id, f"parked call {name} timed out after {timeout}ms", cause="timeout")
            if on_timeout:
                try:
                    on_timeout()
                except Exception:
                    pass

        timer = threading.Timer(timeout / 1000.0, expire)
        timer.daemon = True
        entry.timer = timer  # type: ignore[attr-defined]
        with self._lock:
            existing = self._pending.get(call_id)
            if existing is not None:
                existing.future.set_exception(RuntimeError("park replaced by newer call"))
            self._pending[call_id] = entry
            self._dead.pop(call_id, None)
            timer.start()
        self._emit("parked", {"callId": call_id, "name": name, "kind": kind})
        return entry

    def track(self, call_id: str, name: str) -> PendingRoundTrip:
        """Track a native re-exec / wrapper continuation until pi's toolResult."""
        entry = PendingRoundTrip(call_id=call_id, kind="rt", name=name)
        with self._lock:
            self._pending[call_id] = entry
            self._dead.pop(call_id, None)
        self._emit("tracked", {"callId": call_id, "name": name})
        return entry

    @property
    def pending_ids(self) -> list[str]:
        with self._lock:
            return list(self._pending.keys())

    @property
    def dead_ids(self) -> list[str]:
        with self._lock:
            return list(self._dead.keys())

    def consume_dead(self, call_id: str) -> dict[str, str] | None:
        with self._lock:
            return self._dead.pop(call_id, None)

    def get(self, call_id: str) -> PendingRoundTrip | None:
        with self._lock:
            return self._pending.get(call_id)

    def can_carry(self, call_id: str) -> bool:
        with self._lock:
            entry = self._pending.get(call_id)
            return bool(entry and entry.kind == "bridge" and not entry.escalated)

    def unpark(self, call_id: str, result: Any = None, *, is_error: bool = False,
               state: str = "done") -> bool:
        """Deliver a result for a parked call. Returns True if it was pending."""
        with self._lock:
            entry = self._pending.get(call_id)
            if entry is None:
                return False
            timer = getattr(entry, "timer", None)
            if timer:
                timer.cancel()
            entry.state = "failed" if is_error else state
            entry.result = result
            entry.is_error = is_error
            view = PollView(call_id=call_id, name=entry.name, state=entry.state, result=result,
                            is_error=is_error, poll_count=entry.poll_count,
                            conversation_id=entry.conversation_id)
            self._settled[call_id] = view
            if entry.escalated:
                if not entry.future.done():
                    entry.future.set_result({"poll": True, "callId": call_id, "state": view.state})
            else:
                self._pending.pop(call_id, None)
                if not entry.future.done():
                    if is_error:
                        entry.future.set_exception(RuntimeError(str(result)))
                    else:
                        entry.future.set_result(result)
            self._emit("unparked", {"callId": call_id, "name": entry.name, "state": entry.state,
                                    "isError": is_error})
            return True

    def fail(self, call_id: str, reason: str, *, cause: str = "fail") -> bool:
        with self._lock:
            entry = self._pending.get(call_id)
            if entry is None:
                return False
            timer = getattr(entry, "timer", None)
            if timer:
                timer.cancel()
            self._pending.pop(call_id, None)
            self._dead[call_id] = {"name": entry.name, "reason": reason}
            while len(self._dead) > MAX_PARK_TOMBSTONES:
                oldest = next(iter(self._dead))
                self._dead.pop(oldest, None)
            view = PollView(call_id=call_id, name=entry.name, state="failed", result=reason,
                            is_error=True, poll_count=entry.poll_count,
                            conversation_id=entry.conversation_id)
            if entry.escalated:
                self._settled[call_id] = view
            if not entry.future.done():
                entry.future.set_exception(RuntimeError(reason))
            self._emit("failed", {"callId": call_id, "name": entry.name, "reason": reason, "cause": cause})
            return True

    def fail_all(self, reason: str, *, include_escalated: bool = False) -> int:
        with self._lock:
            ids = list(self._pending.keys())
        failed = 0
        for call_id in ids:
            with self._lock:
                entry = self._pending.get(call_id)
                if entry is None:
                    continue
                if entry.escalated and not include_escalated:
                    continue
                if entry.kind == "rt":
                    timer = getattr(entry, "timer", None)
                    if timer:
                        timer.cancel()
                    self._pending.pop(call_id, None)
                    if not entry.future.done():
                        entry.future.set_exception(RuntimeError(reason))
                    failed += 1
                    continue
            if self.fail(call_id, reason, cause="shutdown"):
                failed += 1
        return failed

    def abort_all(self, reason: str) -> int:
        return self.fail_all(reason, include_escalated=True)

    def escalate(self, call_id: str) -> PollView | None:
        with self._lock:
            entry = self._pending.get(call_id)
            if entry is None or entry.kind != "bridge":
                return None
            entry.escalated = True
            view = PollView(call_id=call_id, name=entry.name, state=entry.state,
                            result=entry.result, is_error=entry.is_error,
                            poll_count=entry.poll_count, conversation_id=entry.conversation_id)
            self._settled[call_id] = view
            if not entry.future.done():
                entry.future.set_result({"poll": True, "callId": call_id, "state": view.state})
            self._emit("escalated", {"callId": call_id, "name": entry.name})
            return view

    def settle_escalated(self, call_id: str, result: Any, *, is_error: bool = False) -> bool:
        with self._lock:
            entry = self._pending.get(call_id)
            if entry is None or not entry.escalated:
                return self.unpark(call_id, result, is_error=is_error)
            entry.state = "failed" if is_error else "done"
            entry.result = result
            entry.is_error = is_error
            self._settled[call_id] = PollView(call_id=call_id, name=entry.name, state=entry.state,
                                              result=result, is_error=is_error, poll_count=entry.poll_count,
                                              conversation_id=entry.conversation_id)
            self._emit("settled", {"callId": call_id, "state": entry.state})
            return True

    def poll(self, call_id: str) -> PollView | None:
        with self._lock:
            entry = self._pending.get(call_id)
            if entry is not None:
                return PollView(call_id=call_id, name=entry.name, state=entry.state,
                                result=entry.result, is_error=entry.is_error,
                                delivered=False, poll_count=entry.poll_count,
                                conversation_id=entry.conversation_id)
            view = self._settled.get(call_id)
            return PollView(**{**view.__dict__}) if view else None

    def note_still_running_poll(self, call_id: str) -> int:
        with self._lock:
            entry = self._pending.get(call_id)
            if entry is not None:
                entry.poll_count += 1
                view = self._settled.get(call_id)
                if view:
                    view.poll_count = entry.poll_count
                return entry.poll_count
            view = self._settled.get(call_id)
            if view is not None:
                view.poll_count += 1
                return view.poll_count
            return 0

    def mark_delivered(self, call_id: str) -> bool:
        with self._lock:
            view = self._settled.get(call_id)
            if view is None:
                return False
            view.delivered = True
            entry = self._pending.get(call_id)
            if entry is not None:
                entry.delivered = True
                if entry.escalated and entry.state != "running":
                    self._pending.pop(call_id, None)
            self._emit("delivered", {"callId": call_id})
            return True

    def wait_for_settle(self, call_id: str, timeout_ms: float, signal: Any = None) -> bool:
        deadline = time.monotonic() + max(0, timeout_ms) / 1000.0
        while time.monotonic() < deadline:
            if signal is not None and getattr(signal, "is_set", lambda: False)():
                return False
            with self._lock:
                view = self._settled.get(call_id)
                entry = self._pending.get(call_id)
                state = view.state if view else (entry.state if entry else None)
            if state and state != "running":
                return True
            time.sleep(0.01)
        return False

    def claim_undelivered(self, call_id: str) -> PollView | None:
        with self._lock:
            view = self._settled.get(call_id)
            entry = self._pending.get(call_id)
            if view is None or view.delivered or view.claimed or view.state == "running":
                return None
            if entry is not None and not entry.escalated:
                return None
            view.claimed = True
            return PollView(**{**view.__dict__})

    def unclaim(self, call_id: str) -> None:
        with self._lock:
            view = self._settled.get(call_id)
            if view:
                view.claimed = False

    def claim_all_undelivered(self) -> list[PollView]:
        with self._lock:
            ids = [cid for cid, v in self._settled.items() if not v.delivered and not v.claimed
                   and v.state != "running"]
        out = []
        for call_id in ids:
            view = self.claim_undelivered(call_id)
            if view:
                out.append(view)
        return out

    def stamp_conversation(self, conversation_id: str) -> None:
        with self._lock:
            for entry in self._pending.values():
                if entry.escalated:
                    entry.conversation_id = conversation_id
                    view = self._settled.get(entry.call_id)
                    if view:
                        view.conversation_id = conversation_id
