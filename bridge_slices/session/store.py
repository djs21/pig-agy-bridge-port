"""Atomic session binding store keyed by engine/profile scoped session keys."""
from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path
from typing import Any

from bridge_kernel.io import atomic_write_json, read_json
from bridge_kernel.locks import file_lock
from bridge_kernel.paths import sessions_path


def normalize_record(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    cid = raw.get("conversationId")
    if not isinstance(cid, str) or not cid:
        return None
    out: dict[str, Any] = {"conversationId": cid}
    if isinstance(raw.get("lastStepIdx"), int) and not isinstance(raw.get("lastStepIdx"), bool):
        out["lastStepIdx"] = raw["lastStepIdx"]
    else:
        out["lastStepIdx"] = -1
    if isinstance(raw.get("lastMessageCount"), int) and not isinstance(raw.get("lastMessageCount"), bool):
        out["lastMessageCount"] = raw["lastMessageCount"]
    else:
        out["lastMessageCount"] = 0
    for key in ("engine", "profile"):
        if isinstance(raw.get(key), str):
            out[key] = raw[key]
    if isinstance(raw.get("updatedAt"), (int, float)) and not isinstance(raw.get("updatedAt"), bool):
        out["updatedAt"] = raw["updatedAt"]
    if raw.get("digestBoundary") is not None:
        out["digestBoundary"] = copy.deepcopy(raw["digestBoundary"])
    if isinstance(raw.get("digestSummaryId"), str):
        out["digestSummaryId"] = raw["digestSummaryId"]
    if isinstance(raw.get("systemPromptHash"), str):
        out["systemPromptHash"] = raw["systemPromptHash"]
    if isinstance(raw.get("systemPromptUpdates"), list):
        out["systemPromptUpdates"] = copy.deepcopy(raw["systemPromptUpdates"])
    if isinstance(raw.get("sync"), dict):
        out["sync"] = copy.deepcopy(raw["sync"])
    if raw.get("freshConversation") is True:
        out["freshConversation"] = True
    return out


class SessionStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else sessions_path()
        self._lock = threading.RLock()
        self._entries: dict[str, dict[str, Any]] = {}
        self._dirty: set[str] = set()
        self._removed: set[str] = set()
        self._load()

    def _read_file(self) -> dict[str, dict[str, Any]]:
        try:
            raw = read_json(self.path, default={})
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        records = raw.get("sessions") if isinstance(raw.get("sessions"), dict) else raw
        if not isinstance(records, dict):
            return {}
        out: dict[str, dict[str, Any]] = {}
        for key, value in records.items():
            if not isinstance(key, str):
                continue
            normalized = normalize_record(value)
            if normalized is not None:
                out[key] = normalized
        return out

    def _load(self) -> None:
        with self._lock:
            self._entries = self._read_file()

    def reload(self) -> None:
        self._load()

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            value = self._entries.get(key)
            return copy.deepcopy(value) if value is not None else None

    def set(self, key: str, record: dict[str, Any]) -> dict[str, Any]:
        normalized = normalize_record(record)
        if normalized is None:
            raise ValueError("session record requires a non-empty conversationId")
        normalized.setdefault("updatedAt", int(time.time() * 1000))
        with self._lock:
            self._entries[key] = copy.deepcopy(normalized)
            self._dirty.add(key)
            self._removed.discard(key)
            self._persist()
        return copy.deepcopy(normalized)

    def delete(self, key: str) -> bool:
        with self._lock:
            existed = key in self._entries
            self._entries.pop(key, None)
            self._dirty.discard(key)
            self._removed.add(key)
            if existed:
                self._persist()
            return existed

    def clear(self, *, engine: str | None = None, profile: str | None = None) -> int:
        removed = 0
        with self._lock:
            for key in list(self._entries):
                record = self._entries[key]
                if engine is not None and record.get("engine") != engine:
                    continue
                if profile is not None and record.get("profile") != profile:
                    continue
                del self._entries[key]
                self._dirty.discard(key)
                self._removed.add(key)
                removed += 1
            if removed:
                self._persist()
        return removed

    def clear_all(self) -> int:
        with self._lock:
            keys = list(self._entries)
            self._entries.clear()
            self._dirty.clear()
            self._removed.update(keys)
            if keys:
                self._persist()
            return len(keys)

    def keys(self) -> list[str]:
        with self._lock:
            return list(self._entries.keys())

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._entries)

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = self.path.with_suffix(self.path.suffix + ".lock")
        with file_lock(lock):
            disk = self._read_file()
            for key in self._removed:
                disk.pop(key, None)
            for key in self._dirty:
                if key in self._entries:
                    disk[key] = copy.deepcopy(self._entries[key])
            atomic_write_json(self.path, disk, mode=0o600, dir_mode=0o700)
            self._entries = disk
            self._dirty.clear()
            self._removed.clear()
