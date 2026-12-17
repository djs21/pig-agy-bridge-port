"""Preempt pi-blocked parked turns before compaction/tree requests."""
from __future__ import annotations

import threading
from typing import Any

COMPACTION_PREEMPT_CAUSE = "compaction"
DEFAULT_CLOSE_TIMEOUT_MS = 5_000


def turn_blocked_on_pi(round_trips: Any) -> bool:
    ids = getattr(round_trips, "pending_ids", []) or []
    poll = getattr(round_trips, "poll", None)
    for call_id in ids:
        view = poll(call_id) if callable(poll) else None
        # poll returns a view for every pending entry; an escalated call has
        # view state and is exposed via the settled registry. Treat entries
        # with explicit poll handles as escalated and therefore not blocking.
        if view is None:
            return True
        if getattr(view, "call_id", call_id) == call_id and getattr(view, "delivered", False) is False:
            # Pending un-escalated view has state "running" and no escalation
            # marker; check can_carry for bridge parks to identify unescalated.
            can_carry = getattr(round_trips, "can_carry", None)
            if callable(can_carry) and can_carry(call_id):
                return True
        else:
            return True
    return False


def preempt_parked_turn_for_compaction(driver: Any, round_trips: Any, *,
                                       close_timeout_ms: int = DEFAULT_CLOSE_TIMEOUT_MS,
                                       log: Any = None) -> bool:
    active = getattr(driver, "active_handle", None)
    if active is None:
        return False
    # Driver may expose active state through `_active` (AcpDriver) or active_handle.
    if not turn_blocked_on_pi(round_trips):
        return False
    closed = threading.Event()
    error_box: list[BaseException] = []

    def do_close() -> None:
        try:
            close = getattr(driver, "close", None)
            if callable(close):
                close()
        except BaseException as exc:  # noqa: BLE001
            error_box.append(exc)
        finally:
            closed.set()

    threading.Thread(target=do_close, daemon=True).start()
    if not closed.wait(close_timeout_ms / 1000.0):
        if callable(log):
            try:
                log("compaction-preempt-close-timeout", {"closeTimeoutMs": close_timeout_ms}, "warn")
            except Exception:
                pass
    elif error_box and callable(log):
        try:
            log("compaction-preempt-close-error", {"error": str(error_box[0])}, "warn")
        except Exception:
            pass
    if callable(log):
        try:
            log("compaction-preempt", {"cause": COMPACTION_PREEMPT_CAUSE}, "info")
        except Exception:
            pass
    return True
