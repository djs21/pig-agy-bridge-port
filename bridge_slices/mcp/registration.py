"""Per-pid bridge MCP registration, suppression marker and stale sweeps."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from bridge_kernel.io import atomic_write_json as write_json_atomic
from bridge_kernel.paths import extensions_data_dir, gemini_home_dir
from bridge_kernel.process import is_pid_alive

DELEGATOR_MAX_AGE_MS = 24 * 60 * 60 * 1000
_REFS_LOCK = threading.Lock()
_REFS: dict[str, int] = {}


def bridge_server_name(pid: int) -> str:
    return f"pi-bridge-{pid}"


def mcp_config_path(home: str | None = None) -> str:
    base = home if home is not None else os.path.expanduser("~")
    return str(gemini_home_dir(base) / "config" / "mcp_config.json")


def read_global_mcp_config(path: str | os.PathLike[str]) -> dict[str, Any]:
    raw = Path(path).read_text(encoding="utf-8").lstrip("\ufeff")
    parsed = {"mcpServers": {}} if raw.strip() == "" else json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("mcp_config.json is not an object")
    return parsed


def _read_config(path: str | os.PathLike[str]) -> tuple[bool, dict[str, Any], str | None]:
    try:
        config = read_global_mcp_config(path)
    except FileNotFoundError:
        return True, {"mcpServers": {}}, None
    except (ValueError, OSError) as exc:
        return False, {"mcpServers": {}}, f"mcp_config.json is not valid JSON; refusing to touch it ({exc})"
    if not isinstance(config.get("mcpServers"), dict):
        config["mcpServers"] = {}
    return True, config, None


def _write_config(path: str | os.PathLike[str], config: dict[str, Any]) -> None:
    write_json_atomic(path, config, dir_mode=0o700)


def bridge_server_entry(*, port: int, token: str, token_header: str, disabled: bool = False) -> dict[str, Any]:
    return {"disabled": disabled, "headers": {token_header: token},
            "serverUrl": f"http://127.0.0.1:{port}/mcp"}


def register_bridge_server(entry: dict[str, Any], config_path: str | None = None, *,
                           marker_path: str | None = None,
                           is_alive: Callable[[int], bool] = is_pid_alive,
                           now: Callable[[], float] = lambda: time.time() * 1000) -> dict[str, Any]:
    config_path = config_path or mcp_config_path()
    marker = read_suppression_marker(marker_path or suppression_marker_path())
    disabled = has_live_delegator(marker, is_alive, now())
    ok, config, reason = _read_config(config_path)
    if not ok:
        return {"wrote": False, "disabled": disabled, "reason": reason}
    config["mcpServers"][bridge_server_name(entry["pid"])] = bridge_server_entry(
        port=entry["port"], token=entry["token"], token_header=entry["tokenHeader"], disabled=disabled)
    _write_config(config_path, config)
    return {"wrote": True, "disabled": disabled}


def unregister_bridge_server(pid: int, config_path: str | None = None) -> dict[str, Any]:
    path = config_path or mcp_config_path()
    ok, config, _ = _read_config(path)
    if not ok:
        return {"wrote": False}
    name = bridge_server_name(pid)
    if name not in config["mcpServers"]:
        return {"wrote": False}
    del config["mcpServers"][name]
    _write_config(path, config)
    return {"wrote": True}


def set_bridge_entries_disabled(disabled: bool, config_path: str | None = None) -> dict[str, Any]:
    path = config_path or mcp_config_path()
    ok, config, reason = _read_config(path)
    if not ok:
        return {"wrote": False, "changed": 0, "reason": reason}
    changed = 0
    for name, entry in list(config["mcpServers"].items()):
        if not (name.startswith("pi-bridge-") and name[len("pi-bridge-"):].isdigit()):
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("disabled") is True and disabled:
            continue
        if (entry.get("disabled") is True) == disabled:
            continue
        entry["disabled"] = disabled
        changed += 1
    if changed == 0:
        return {"wrote": False, "changed": 0}
    _write_config(path, config)
    return {"wrote": True, "changed": changed}


def suppression_marker_path(agent_dir: str | None = None) -> str:
    return str(extensions_data_dir(agent_dir) / "suppression.json")


def read_suppression_marker(path: str | os.PathLike[str]) -> dict[str, Any]:
    try:
        parsed = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(parsed, dict) or not isinstance(parsed.get("delegators"), dict):
            return {"delegators": {}}
        return parsed
    except (OSError, ValueError):
        return {"delegators": {}}


def _write_marker(path: str | os.PathLike[str], marker: dict[str, Any]) -> None:
    write_json_atomic(path, marker, dir_mode=0o700)


def _best_effort_marker(path: str | os.PathLike[str], marker: dict[str, Any]) -> None:
    try:
        _write_marker(path, marker)
    except OSError:
        pass


def _delegator_live(pid: str, entry: Any, is_alive: Callable[[int], bool], now_ms: float) -> bool:
    try:
        n = int(pid)
    except (TypeError, ValueError):
        return False
    since = entry.get("since") if isinstance(entry, dict) and isinstance(entry.get("since"), (int, float)) else 0
    return n > 0 and now_ms - since < DELEGATOR_MAX_AGE_MS and is_alive(n)


def prune_delegators(marker: dict[str, Any], is_alive: Callable[[int], bool], now_ms: float) -> tuple[dict[str, Any], list[str]]:
    kept: dict[str, Any] = {"delegators": {}}
    pruned: list[str] = []
    for pid, entry in marker.get("delegators", {}).items():
        if _delegator_live(pid, entry, is_alive, now_ms):
            kept["delegators"][pid] = {"since": entry["since"]}
        else:
            pruned.append(pid)
    return kept, pruned


def has_live_delegator(marker: dict[str, Any], is_alive: Callable[[int], bool], now_ms: float) -> bool:
    return any(_delegator_live(pid, entry, is_alive, now_ms) for pid, entry in marker.get("delegators", {}).items())


def acquire_bridge_suppression(*, config_path: str | None = None, marker_path: str | None = None,
                               pid: int | None = None, is_alive: Callable[[int], bool] = is_pid_alive,
                               now: Callable[[], float] = lambda: time.time() * 1000) -> Callable[[], None]:
    config_path = config_path or mcp_config_path()
    marker_path = marker_path or suppression_marker_path()
    pid = os.getpid() if pid is None else pid
    key = f"{os.path.realpath(marker_path)}\0{pid}"
    with _REFS_LOCK:
        refs = _REFS.get(key, 0) + 1
        _REFS[key] = refs
        if refs == 1:
            marker = read_suppression_marker(marker_path)
            marker["delegators"][str(pid)] = {"since": now()}
            _best_effort_marker(marker_path, marker)
            set_bridge_entries_disabled(True, config_path)
    released = False

    def release() -> None:
        nonlocal released
        if released:
            return
        released = True
        with _REFS_LOCK:
            left = max(0, _REFS.get(key, 1) - 1)
            if left == 0:
                _REFS.pop(key, None)
            else:
                _REFS[key] = left
        if left == 0:
            marker = read_suppression_marker(marker_path)
            marker["delegators"].pop(str(pid), None)
            kept, _ = prune_delegators(marker, is_alive, now())
            _best_effort_marker(marker_path, kept)
            fresh = read_suppression_marker(marker_path)
            if not fresh["delegators"]:
                set_bridge_entries_disabled(False, config_path)
    return release


def heal_bridge_suppression(*, config_path: str | None = None, marker_path: str | None = None,
                            is_alive: Callable[[int], bool] = is_pid_alive,
                            now: Callable[[], float] = lambda: time.time() * 1000) -> dict[str, Any]:
    config_path = config_path or mcp_config_path()
    marker_path = marker_path or suppression_marker_path()
    marker = read_suppression_marker(marker_path)
    kept, pruned = prune_delegators(marker, is_alive, now())
    if pruned:
        _best_effort_marker(marker_path, kept)
    fresh = read_suppression_marker(marker_path)
    if fresh["delegators"]:
        return {"pruned": pruned, "reEnabled": False}
    flip = set_bridge_entries_disabled(False, config_path)
    return {"pruned": pruned, "reEnabled": flip["changed"] > 0, "reason": flip.get("reason")}


def sweep_stale_bridge_servers(config_path: str | None = None,
                               is_alive: Callable[[int], bool] = is_pid_alive) -> dict[str, Any]:
    path = config_path or mcp_config_path()
    ok, config, reason = _read_config(path)
    if not ok:
        return {"removed": [], "reason": reason}
    removed: list[str] = []
    for name in list(config["mcpServers"]):
        if not (name.startswith("pi-bridge-") and name[len("pi-bridge-"):].isdigit()):
            continue
        pid = int(name[len("pi-bridge-"):])
        if not is_alive(pid):
            del config["mcpServers"][name]
            removed.append(name)
    if removed:
        _write_config(path, config)
    return {"removed": removed}
