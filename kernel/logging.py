"""Daily NDJSON logger with secret scrubbing and retention."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .redact import SECRET_KEY_RE, redact_text

MAX_STRING = 2000
MAX_DEPTH = 6
MAX_RECORD = 4000
LEVELS = {"debug": 10, "info": 20, "warn": 30, "error": 40}


def scrub_value(value: Any, depth: int = 0) -> Any:
    if value is None:
        return None
    if isinstance(value, BaseException):
        return {"name": type(value).__name__, "message": scrub_value(str(value), depth),
                "stack": scrub_value(getattr(value, "__traceback__", None) and str(value), depth)}
    if isinstance(value, str):
        clean = redact_text(value)
        return clean[:MAX_STRING] + "…(truncated)" if len(clean) > MAX_STRING else clean
    if isinstance(value, (int, float, bool)):
        return value
    if depth >= MAX_DEPTH:
        return "(depth limit)"
    if isinstance(value, (list, tuple)):
        return [scrub_value(v, depth + 1) for v in list(value)[:50]]
    if isinstance(value, dict):
        out = {}
        for key, val in value.items():
            out[str(key)] = "[redacted]" if SECRET_KEY_RE.search(str(key)) else scrub_value(val, depth + 1)
        return out
    return scrub_value(str(value), depth)


class DailyLogger:
    def __init__(self, directory: str | Path, *, retention_days: int = 14,
                 debug: bool | None = None, now: Callable[[], datetime] | None = None) -> None:
        self.dir = Path(directory)
        self.retention_days = retention_days
        if debug is None:
            debug = (os.environ.get("AGY_DEBUG", "").lower() in ("1", "true", "on"))
        self.debug = debug
        self._now = now or datetime.now
        self._lock = threading.Lock()
        self._pruned = False

    def today_path(self) -> Path:
        return self.dir / f"{self._now().strftime('%Y-%m-%d')}.ndjson"

    def _prune(self) -> None:
        if self._pruned:
            return
        self._pruned = True
        cutoff = time.time() - self.retention_days * 86400
        try:
            for entry in self.dir.iterdir():
                if entry.suffix == ".ndjson" and entry.stat().st_mtime < cutoff:
                    entry.unlink(missing_ok=True)
        except OSError:
            pass

    def log(self, event: str, data: Any = None, level: str = "info") -> None:
        if not self.debug and LEVELS.get(level, 20) < LEVELS["error"]:
            return
        record = {"time": datetime.now().isoformat(timespec="milliseconds"),
                  "level": level, "event": event, "data": scrub_value(data)}
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))[:MAX_RECORD] + "\n"
        with self._lock:
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                self._prune()
                with open(self.today_path(), "a", encoding="utf-8") as handle:
                    handle.write(line)
            except OSError:
                pass

    def flush(self) -> None:
        return None


def create_daily_logger(directory: str | Path, **kwargs: Any) -> DailyLogger:
    return DailyLogger(directory, **kwargs)
