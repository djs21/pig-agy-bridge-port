"""File-based advisory locks and the process-wide FIFO dialog lock."""
from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

_ASYNC_LOCKS: dict[str, threading.Lock] = {}
_ASYNC_GUARD = threading.Lock()


def _thread_lock(key: str) -> threading.Lock:
    with _ASYNC_GUARD:
        lock = _ASYNC_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _ASYNC_LOCKS[key] = lock
        return lock


@contextmanager
def dialog_lock(key: str = "pi-me.dialog-lock") -> Iterator[None]:
    """FIFO in-process lock serializing human-facing dialogs across threads."""
    lock = _thread_lock(key)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


@contextmanager
def file_lock(path: str | Path, stale_after: float = 120.0, timeout: float = 10.0,
              poll: float = 0.05) -> Iterator[None]:
    """Exclusive lock file with stale-owner cleanup and bounded wait."""
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    while True:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()}\n{time.time()}\n")
            break
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
                if age > stale_after:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError(f"lock timeout: {lock_path}")
            time.sleep(poll)
    try:
        yield
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass
