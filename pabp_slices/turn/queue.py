"""Per-session serial asynchronous turn queue with steer and abort support."""
from __future__ import annotations

import threading
import time
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class QueuedTurn:
    session_id: str
    task: Callable[[], Any]
    future: Future = field(default_factory=Future)
    enqueued_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)
    cancelled: bool = False
    started: bool = False
    cancel_hook: Callable[[], None] | None = None


DEFAULT_QUEUED_MESSAGE = {
    "queued": True,
    "steering": False,
    "position": 0,
}


def ensure_queued_message_defaults(message: Any, position: int = 0) -> dict[str, Any]:
    if not isinstance(message, dict):
        return {**DEFAULT_QUEUED_MESSAGE, "position": position}
    out = dict(message)
    if not isinstance(out.get("queued"), bool):
        out["queued"] = True
    if not isinstance(out.get("steering"), bool):
        out["steering"] = False
    if not isinstance(out.get("position"), int) or isinstance(out.get("position"), bool):
        out["position"] = position
    return out


class _SessionQueue:
    def __init__(self, session_id: str, on_change: Callable[[str, dict[str, Any]], None] | None = None) -> None:
        self.session_id = session_id
        self.on_change = on_change
        self.pending: deque[QueuedTurn] = deque()
        self.active: QueuedTurn | None = None
        self.steer: QueuedTurn | None = None
        self.lock = threading.RLock()
        self.worker: threading.Thread | None = None
        self.aborted = False

    def emit(self, event: str, **data: Any) -> None:
        if callable(self.on_change):
            try:
                self.on_change(event, {"sessionId": self.session_id, **data})
            except Exception:
                pass


class TurnQueue:
    def __init__(self, on_change: Callable[[str, dict[str, Any]], None] | None = None) -> None:
        self.on_change = on_change
        self._lock = threading.RLock()
        self._queues: dict[str, _SessionQueue] = {}

    def _queue(self, session_id: str) -> _SessionQueue:
        queue = self._queues.get(session_id)
        if queue is None:
            queue = _SessionQueue(session_id, self.on_change)
            self._queues[session_id] = queue
        return queue

    def submit(self, session_id: str, task: Callable[[], Any], *, metadata: dict[str, Any] | None = None,
               cancel_hook: Callable[[], None] | None = None) -> QueuedTurn:
        with self._lock:
            queue = self._queue(session_id)
            turn = QueuedTurn(session_id=session_id, task=task, metadata=dict(metadata or {}),
                              cancel_hook=cancel_hook)
            with queue.lock:
                if queue.aborted:
                    queue.aborted = False
                queue.pending.append(turn)
                position = len(queue.pending) - 1
                active = queue.active is not None
                self._start_worker(queue)
            if active:
                queue.emit("queued", position=position, metadata=turn.metadata)
            return turn

    def steer(self, session_id: str, task: Callable[[], Any], *,
              metadata: dict[str, Any] | None = None) -> QueuedTurn:
        """Insert a steering turn to run immediately after the active turn."""
        with self._lock:
            queue = self._queue(session_id)
            turn = QueuedTurn(session_id=session_id, task=task, metadata={**(metadata or {}), "steering": True})
            with queue.lock:
                queue.steer = turn
                self._start_worker(queue)
            queue.emit("steered", metadata=turn.metadata)
            return turn

    def _start_worker(self, queue: _SessionQueue) -> None:
        if queue.worker is not None and queue.worker.is_alive():
            return
        queue.worker = threading.Thread(target=self._drain, args=(queue,), daemon=True)
        queue.worker.start()

    def _drain(self, queue: _SessionQueue) -> None:
        while True:
            with self._lock:
                with queue.lock:
                    turn = queue.steer
                    queue.steer = None
                    if turn is None:
                        if not queue.pending:
                            queue.worker = None
                            return
                        turn = queue.pending.popleft()
                    queue.active = turn
                    turn.started = True
                    pending_count = len(queue.pending)
            if turn.cancelled:
                if not turn.future.done():
                    turn.future.cancel()
                with queue.lock:
                    queue.active = None
                continue
            if pending_count:
                queue.emit("queue-status", pending=pending_count)
            try:
                result = turn.task()
            except BaseException as exc:  # noqa: BLE001 - propagate to caller future
                if not turn.future.done():
                    turn.future.set_exception(exc)
            else:
                if not turn.future.done():
                    turn.future.set_result(result)
            with self._lock:
                with queue.lock:
                    queue.active = None

    def abort(self, session_id: str, *, clear_pending: bool = True) -> dict[str, Any]:
        with self._lock:
            queue = self._queues.get(session_id)
            if queue is None:
                return {"aborted": False, "cleared": 0}
            with queue.lock:
                active = queue.active
                cleared = 0
                if clear_pending:
                    for turn in list(queue.pending):
                        turn.cancelled = True
                        if not turn.future.done():
                            turn.future.cancel()
                        cleared += 1
                    queue.pending.clear()
                    if queue.steer is not None:
                        queue.steer.cancelled = True
                        if not queue.steer.future.done():
                            queue.steer.future.cancel()
                        queue.steer = None
                        cleared += 1
                active_cancelled = False
                if active is not None and not active.future.done() and active.cancel_hook:
                    try:
                        active.cancel_hook()
                        active_cancelled = True
                    except Exception:
                        pass
            queue.emit("aborted", cleared=cleared)
            return {"aborted": active is not None, "activeCancelled": active_cancelled, "cleared": cleared}

    def abort_all(self) -> int:
        with self._lock:
            sessions = list(self._queues)
        return sum(self.abort(sid)["cleared"] for sid in sessions)

    def pending_count(self, session_id: str) -> int:
        with self._lock:
            queue = self._queues.get(session_id)
            if queue is None:
                return 0
            with queue.lock:
                return len(queue.pending) + (1 if queue.steer else 0)

    def is_active(self, session_id: str) -> bool:
        with self._lock:
            queue = self._queues.get(session_id)
            return bool(queue and queue.active is not None)

    def wait_idle(self, session_id: str, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else time.time() + timeout
        while True:
            with self._lock:
                queue = self._queues.get(session_id)
                if queue is None:
                    return True
                with queue.lock:
                    done = queue.active is None and not queue.pending and queue.steer is None
                    worker = queue.worker
            if done and (worker is None or not worker.is_alive()):
                return True
            if deadline is not None and time.time() >= deadline:
                return False
            time.sleep(0.005)
