"""Settings.json queued-messages delivery helper shared by both engines."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from bridge_kernel.io import atomic_write_json

QUEUED_MESSAGES_SEND_IMMEDIATELY = "send-immediately"


def default_cli_settings_path() -> Path:
    home = os.environ.get("AGY_GEMINI_HOME")
    base = Path(home) if home else Path.home() / ".gemini"
    return base / "antigravity-cli" / "settings.json"


def _result(path: Path, updated: bool, value: str = "", error: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"path": str(path), "updated": updated, "value": value}
    if error is not None:
        out["error"] = error
    return out


def ensure_queued_messages_in_file(file_path: str | Path, opts: dict[str, Any] | str | None = None) -> dict[str, Any]:
    options = {"defaultValue": opts} if isinstance(opts, str) else dict(opts or {})
    default_value = options.get("defaultValue") or QUEUED_MESSAGES_SEND_IMMEDIATELY
    only_if_dir_exists = bool(options.get("onlyIfDirExists", False))
    path = Path(file_path)
    try:
        if path.exists():
            path = Path(os.path.realpath(path))
    except OSError:
        pass
    if only_if_dir_exists and not path.parent.exists():
        return _result(path, False)
    settings: dict[str, Any] = {}
    if path.exists():
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            return _result(path, False, error=str(exc))
        if raw.strip():
            try:
                parsed = json.loads(raw)
            except ValueError as exc:
                return _result(path, False, error=f"malformed JSON in {path}: {exc}")
            if not isinstance(parsed, dict):
                return _result(path, False, error=f"settings.json is not an object: {path}")
            settings = parsed
    current = settings.get("queuedMessages")
    if isinstance(current, str) and current.strip():
        return _result(path, False, current)
    settings["queuedMessages"] = default_value
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, settings, mode=0o600)
    except Exception as exc:
        return _result(path, False, error=str(exc))
    return _result(path, True, default_value)


def ensure_queued_messages_in_default_file() -> dict[str, Any]:
    return ensure_queued_messages_in_file(default_cli_settings_path())
