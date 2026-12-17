"""Fold consecutive bridge_poll_result display events into one counted run."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

_STATE_RANK = {"running": 0, "done": 1, "failed": 2}


def _iso(at: Any) -> str:
    if isinstance(at, datetime):
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        return at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(at, str):
        return at
    if isinstance(at, (int, float)):
        return datetime.fromtimestamp(at / 1000.0, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    return _iso(datetime.now(timezone.utc))


class PollRunFolder:
    def __init__(self) -> None:
        self._run: dict[str, Any] | None = None

    @property
    def open(self) -> dict[str, Any] | None:
        return copy.deepcopy(self._run) if self._run else None

    def add(self, target: str, state: str, at: Any = None) -> dict[str, Any] | None:
        if state not in _STATE_RANK:
            state = "running"
        timestamp = _iso(at or datetime.now(timezone.utc))
        closed = None
        if self._run and self._run["target"] != target:
            closed = self._close()
        if self._run is None:
            self._run = {"target": target, "count": 0, "state": "running",
                         "firstAt": timestamp, "lastAt": timestamp}
        self._run["count"] += 1
        self._run["lastAt"] = timestamp
        if _STATE_RANK[state] > _STATE_RANK[self._run["state"]]:
            self._run["state"] = state
        return closed

    def flush(self) -> dict[str, Any] | None:
        return self._close() if self._run is not None else None

    def _close(self) -> dict[str, Any]:
        run = self._run
        self._run = None
        return run  # type: ignore[return-value]

    def note_non_poll_event(self) -> dict[str, Any] | None:
        """Any non-poll display event closes the run."""
        return self.flush()
