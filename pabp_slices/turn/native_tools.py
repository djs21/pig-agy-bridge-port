"""Read-only agy tool mapping and display-only wrapper replay store."""
from __future__ import annotations

import threading
from typing import Any

VIEW_PATH_KEYS = ("path", "Path", "AbsolutePath", "absolute_path", "TargetFile", "target_file", "FilePath", "file_path")
START_LINE_KEYS = ("StartLine", "start_line", "startLine")
END_LINE_KEYS = ("EndLine", "end_line", "endLine")
LIST_PATH_KEYS = ("path", "Path", "DirectoryPath", "directory", "Directory")
GREP_PATTERN_KEYS = ("query", "Query", "pattern", "Pattern")
GREP_PATH_KEYS = ("search_path", "SearchPath", "path", "Path")
FIND_PATTERN_KEYS = ("pattern", "Pattern", "glob", "name")
FIND_PATH_KEYS = ("search_directory", "SearchDirectory", "path", "Path", "directory")


def _str(args: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _num(args: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    for key in keys:
        value = args.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
    return None


def _only_keys(args: dict[str, Any], allowed: tuple[str, ...]) -> bool:
    accepted = set(allowed)
    return all(key in accepted for key in args)


def map_agy_tool_to_native(tool: str, args: Any) -> dict[str, Any] | None:
    """Map safe read-only agy tools onto real Pi builtin calls."""
    data = args if isinstance(args, dict) else {}
    if tool in ("read_file", "view_file"):
        keys = VIEW_PATH_KEYS + START_LINE_KEYS + END_LINE_KEYS
        if not _only_keys(data, keys):
            return None
        path = _str(data, VIEW_PATH_KEYS)
        start = _num(data, START_LINE_KEYS)
        end = _num(data, END_LINE_KEYS)
        if not path or (start is not None and start <= 0) or (end is not None and end <= 0):
            return None
        if (end is not None and start is None) or (start is not None and end is not None and end < start):
            return None
        out: dict[str, Any] = {"path": path}
        if start is not None:
            out["offset"] = start
        if start is not None and end is not None:
            out["limit"] = end - start + 1
        return {"tool": "read", "args": out}
    if tool == "list_dir":
        if not _only_keys(data, LIST_PATH_KEYS):
            return None
        path = _str(data, LIST_PATH_KEYS)
        return {"tool": "ls", "args": {"path": path}} if path else None
    if tool == "grep_search":
        if not _only_keys(data, GREP_PATTERN_KEYS + GREP_PATH_KEYS):
            return None
        pattern = _str(data, GREP_PATTERN_KEYS)
        path = _str(data, GREP_PATH_KEYS)
        if not pattern:
            return None
        return {"tool": "grep", "args": {"pattern": pattern, **({"path": path} if path else {})}}
    if tool == "find_by_name":
        if not _only_keys(data, FIND_PATTERN_KEYS + FIND_PATH_KEYS):
            return None
        pattern = _str(data, FIND_PATTERN_KEYS)
        path = _str(data, FIND_PATH_KEYS)
        if not pattern:
            return None
        return {"tool": "find", "args": {"pattern": pattern, **({"path": path} if path else {})}}
    return None


# Compatibility alias matching the reference TypeScript export name.
mapAgyToolToNative = map_agy_tool_to_native


class WrapperReplay:
    """Single-use output replay for the display-only `antigravity` wrapper tool."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._map: dict[str, str] = {}

    def set(self, key: str, output: str) -> None:
        with self._lock:
            self._map[key] = output

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._map.get(key)

    def take(self, key: str) -> str | None:
        with self._lock:
            return self._map.pop(key, None)

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._map)
