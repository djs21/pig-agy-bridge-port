"""Thread-safe activity queue shared by a live driver turn and provider streams."""
from __future__ import annotations

import threading
from typing import Any


class TurnChannel:
    """Buffers driver activities so a parked stream can resume the same turn."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._queue: list[dict[str, Any]] = []
        self.closed = False

    def push(self, item: dict[str, Any]) -> None:
        with self._cond:
            if self.closed:
                return
            self._queue.append(item)
            self._cond.notify_all()

    def take(self, outcome: Any = None, timeout: float = 0.05) -> list[dict[str, Any]]:
        with self._cond:
            while not self._queue and not self.closed:
                if outcome is not None and outcome.done():
                    break
                self._cond.wait(timeout)
            items = self._queue
            self._queue = []
            return items

    def take_now(self) -> list[dict[str, Any]]:
        with self._cond:
            items = self._queue
            self._queue = []
            return items

    def prepend(self, items: list[dict[str, Any]]) -> None:
        if not items:
            return
        with self._cond:
            if not self.closed:
                self._queue = list(items) + self._queue
                self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self.closed = True
            self._cond.notify_all()
