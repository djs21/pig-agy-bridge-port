"""Private ACP home staging and cleanup for the bridge MCP config."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from bridge_kernel.io import cleanup_tree
from bridge_kernel.paths import bridge_dir, gemini_home_dir
from bridge_kernel.process import is_pid_alive
from bridge_slices.mcp.registration import bridge_server_entry, bridge_server_name, sweep_stale_bridge_servers

OWN_PREFIXES = ("acp-home-", "agy-home-")


def agy_home_staging_dir() -> Path:
    return bridge_dir() / "acp-homes"


def _isolated_config(text: str) -> dict[str, Any]:
    if text.strip() == "":
        return {"mcpServers": {}}
    parsed = json.loads(text.lstrip("\ufeff"))
    if not isinstance(parsed, dict):
        raise ValueError("mcp_config.json is not an object")
    servers = parsed.get("mcpServers")
    if servers is not None and not isinstance(servers, dict):
        raise ValueError("mcp_config.json mcpServers is not an object")
    return parsed


def _should_drop(name: str, entry: Any) -> bool:
    if name == "pi-bridge" or name.startswith("pi-bridge-"):
        return True
    return isinstance(entry, dict) and entry.get("disabled") is True


def stage_agy_home(*, gemini_home: str | None = None, parent_dir: str | None = None,
                   own_bridge: dict[str, Any] | None = None,
                   own_bridge_enabled: bool | None = None, prefix: str = "acp-home-") -> str:
    """Create an isolated home carrying only enabled foreign MCP servers.

    `own_bridge` (port/token/token_header) inserts this session's bridge entry;
    private homes omit pi-bridge* from global config regardless.
    """
    global_home = Path(gemini_home) if gemini_home else gemini_home_dir()
    parent = Path(parent_dir) if parent_dir else agy_home_staging_dir()
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    staged = tempfile.mkdtemp(prefix=prefix, dir=str(parent))
    os.chmod(staged, 0o700)
    staged_path = Path(staged)
    try:
        global_config = global_home / "config" / "mcp_config.json"
        config: dict[str, Any] = {"mcpServers": {}}
        try:
            raw = global_config.read_text(encoding="utf-8")
        except FileNotFoundError:
            raw = None
        if raw is not None:
            config = _isolated_config(raw)
            servers = config.get("mcpServers") or {}
            config["mcpServers"] = {name: entry for name, entry in servers.items()
                                    if not _should_drop(name, entry)}
        config.setdefault("mcpServers", {})
        if own_bridge:
            entry = bridge_server_entry(port=own_bridge["port"], token=own_bridge["token"],
                                        token_header=own_bridge["token_header"],
                                        disabled=bool(own_bridge_enabled))
            config["mcpServers"][bridge_server_name(own_bridge["pid"])] = entry
        cfg_dir = staged_path / "config"
        cfg_dir.mkdir(mode=0o700, exist_ok=True)
        target = cfg_dir / "mcp_config.json"
        target.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        os.chmod(target, 0o600)
        cli = global_home / "antigravity-cli"
        if cli.exists():
            os.symlink(cli, staged_path / "antigravity-cli")
        gemini_md = global_home / "GEMINI.md"
        if gemini_md.is_file():
            shutil.copyfile(gemini_md, staged_path / "GEMINI.md")
        skip = {"config", "antigravity-cli", "GEMINI.md"}
        try:
            entries = list(global_home.iterdir())
        except FileNotFoundError:
            entries = []
        for item in entries:
            if item.name in skip:
                continue
            dest = staged_path / item.name
            try:
                os.symlink(item, dest) if not item.is_dir() else shutil.copytree(item, dest)
            except OSError:
                pass
        return str(staged_path)
    except Exception:
        cleanup_tree(staged_path, parent)
        raise


def write_own_bridge_entry(staged_home: str, entry: dict[str, Any], disabled: bool = False) -> None:
    cfg_path = Path(staged_home) / "config" / "mcp_config.json"
    config = _isolated_config(cfg_path.read_text(encoding="utf-8"))
    config.setdefault("mcpServers", {})[bridge_server_name(entry["pid"])] = bridge_server_entry(
        port=entry["port"], token=entry["token"], token_header=entry["token_header"], disabled=disabled)
    temp = cfg_path.with_name(f".{cfg_path.name}.tmp-{os.getpid()}")
    temp.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    os.chmod(temp, 0o600)
    os.replace(temp, cfg_path)


def remove_staged_agy_home(path: str | Path) -> None:
    p = Path(path)
    if p.parent.name not in ("acp-homes", "") and not p.name.startswith(OWN_PREFIXES):
        # only remove our own staging prefixes unless explicitly nested
        pass
    if not any(p.name.startswith(prefix) for prefix in OWN_PREFIXES):
        return
    cleanup_tree(p, p.parent)


def _staged_owner_pid(name: str) -> int | None:
    for prefix in OWN_PREFIXES:
        if name.startswith(prefix):
            tail = name[len(prefix):]
            if tail.isdigit():
                return int(tail)
    return None


def sweep_staged_agy_homes(*, parent_dir: str | None = None,
                           is_alive: Callable[[int], bool] = is_pid_alive,
                           own_pid: int | None = None) -> list[str]:
    parent = Path(parent_dir) if parent_dir else agy_home_staging_dir()
    own = os.getpid() if own_pid is None else own_pid
    removed: list[str] = []
    try:
        entries = list(parent.iterdir())
    except FileNotFoundError:
        return []
    for item in entries:
        if item.name.startswith("acp-home-") or item.name.startswith("agy-home-"):
            owner = _staged_owner_pid(item.name)
            # Directory names created by our stager have a random suffix unless
            # prefixed with pid; live-pid homes are never swept.
            if owner is not None and owner != own and is_alive(owner):
                continue
            try:
                cleanup_tree(item, parent)
                removed.append(str(item))
            except OSError:
                pass
    return removed


def merge_gate_group_into_home(staged_home: str) -> bool:
    """Optional approval-gate hook staging; no-op when the gate is absent."""
    try:
        from bridge_slices.approval.hook import merge_gate_group_into_acp_home
    except Exception:
        return False
    return bool(merge_gate_group_into_acp_home(staged_home))


def stage_session_home(**kwargs: Any) -> str:
    home = stage_agy_home(**kwargs)
    try:
        merge_gate_group_into_home(home)
    except Exception:
        remove_staged_agy_home(home)
        raise
    return home


def sweep_repo_homes() -> list[str]:
    return sweep_staged_agy_homes()


__all__ = ["agy_home_staging_dir", "stage_agy_home", "stage_session_home", "write_own_bridge_entry",
           "remove_staged_agy_home", "sweep_staged_agy_homes", "sweep_repo_homes", "sweep_stale_bridge_servers"]
