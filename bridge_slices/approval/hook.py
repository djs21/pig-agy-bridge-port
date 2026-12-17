"""Staging and cleanup for the approval gate hook configuration."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

from bridge_kernel.io import atomic_write_text
from bridge_kernel.redact import redact_text

HOOK_GROUP = "pi-bridge-gate"
GATE_GROUP_PREFIX = "pi-bridge-gate"
GATED_AGY_TOOLS = "create_file|write_to_file|write_file|replace_file_content|multi_replace_file_content|edit_file|run_command"
GATED_AGY_TOOL_SET = set(GATED_AGY_TOOLS.split("|"))


def gate_group_key(pid: int | None = None) -> str:
    return f"{GATE_GROUP_PREFIX}-{os.getpid() if pid is None else pid}"


def pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0); return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def gate_group_pid(group: Any) -> int | None:
    import re
    m = re.search(r"approval-hook-(\d+)\.(?:py|js)", json.dumps(group))
    return int(m.group(1)) if m else None


def staged_timeout_seconds(park_budget_ms: int) -> int:
    return max(60, -(-int(park_budget_ms) // 1000) + 60)


def hook_script_source(*, port: int, token: str, deadline_ms: int) -> str:
    post_timeout = min(10, max(1, int(deadline_ms // 1000)))
    return f'''#!/usr/bin/env python3
"""Bridge approval hook (generated; do not edit)."""
import json, sys, time, urllib.request, urllib.error, urllib.parse
PORT = {int(port)}
TOKEN = {json.dumps(token)}
DEADLINE_MS = {int(deadline_ms)}
POST_TIMEOUT_S = {post_timeout}
def request(method, path, body=None, timeout=10):
    data = body.encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{{PORT}}{{path}}", data=data, method=method,
                                 headers={{"content-type": "application/json", "x-bridge-token": TOKEN}})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))
def deny(reason):
    print(json.dumps({{"decision": "deny", "reason": reason}})); sys.exit(0)
body = sys.stdin.read()
ticket = ""
try:
    resp = request("POST", "/approval", body, POST_TIMEOUT_S)
    if isinstance(resp, dict) and isinstance(resp.get("decision"), str):
        print(json.dumps(resp)); sys.exit(0)
    ticket = resp.get("ticket", "") if isinstance(resp, dict) else ""
except Exception:
    pass
if not ticket:
    deny("approval gate unreachable (bridge down?)")
deadline = time.time() + DEADLINE_MS / 1000.0
while time.time() < deadline:
    time.sleep(0.5)
    try:
        remaining = max(0.05, deadline - time.time())
        resp = request("GET", "/approval/" + urllib.parse.quote(ticket), None, min(remaining, 30))
        if resp.get("status") != "pending":
            if isinstance(resp.get("decision"), str):
                print(json.dumps(resp)); sys.exit(0)
            deny("gate returned no decision")
    except Exception:
        pass
deny("approval gate deadline exceeded")
'''


def build_gate_group(*, port: int, token: str, script_path: str, park_budget_ms: int) -> dict[str, Any]:
    return {"enabled": True, "PreToolUse": [{"matcher": GATED_AGY_TOOLS, "hooks": [{
        "type": "command", "command": f"python3 {json.dumps(script_path)}",
        "timeout": staged_timeout_seconds(park_budget_ms)}]}]}


def gate_hooks_file(dir_path: str | Path) -> Path:
    return Path(dir_path) / ".agents" / "hooks.json"


def _bridge_dir() -> Path:
    env = os.environ.get("AGY_BRIDGE_DIR")
    return Path(env) if env else Path.home() / ".pi" / "agent" / "antigravity-bridge"


def gate_hooks_staged(dir_path: str | Path | None = None) -> bool:
    return gate_hooks_file(Path(dir_path) if dir_path is not None else _bridge_dir()).exists()


def stage_gate_hooks(dir_path: str | Path, opts: dict[str, Any]) -> dict[str, Any]:
    file = gate_hooks_file(dir_path)
    data = {gate_group_key(): build_gate_group(**{k: opts[k] for k in ("port", "token", "script_path", "park_budget_ms")})}
    next_text = json.dumps(data, indent=2) + "\n"
    try:
        if file.read_text(encoding="utf-8") == next_text:
            return {"wrote": False, "reason": "already staged"}
    except OSError:
        pass
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_write_text(file, next_text, mode=0o600)
    return {"wrote": True}


def merge_gate_group_into_acp_home(staged_home: str | Path, source_dir: str | Path | None = None) -> dict[str, Any]:
    source = gate_hooks_file(Path(source_dir) if source_dir is not None else _bridge_dir())
    try:
        staged = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"wrote": False, "reason": "no staged gate"}
    except Exception as exc:
        raise RuntimeError(f"staged approval-gate file unreadable: {exc}")
    key = gate_group_key()
    group = staged.get(key) if isinstance(staged, dict) else None
    if not isinstance(group, dict) or not group:
        raise RuntimeError(f"staged approval-gate file has no usable group for this session ({key}); failing closed")
    target = Path(staged_home) / "config" / "hooks.json"
    merged: dict[str, Any] = {}
    try:
        existing = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(existing, dict):
            merged = existing
    except Exception:
        pass
    merged[key] = group
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_write_text(target, json.dumps(merged, indent=2) + "\n", mode=0o600)
    return {"wrote": True}


def remove_gate_hooks(dir_path: str | Path | None = None) -> dict[str, Any]:
    file = gate_hooks_file(Path(dir_path) if dir_path is not None else _bridge_dir())
    if not file.exists():
        return {"wrote": False, "reason": "no hooks.json"}
    try:
        file.unlink(); return {"wrote": True}
    except OSError:
        return {"wrote": False, "reason": "remove failed"}


def sweep_workspace_gate_groups(workspace_dir: str | Path) -> int:
    file = Path(workspace_dir) / ".agents" / "hooks.json"
    try:
        if file.is_symlink():
            return 0
        current = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(current, dict):
            return 0
    except Exception:
        return 0
    swept = 0
    for key in list(current.keys()):
        if not (key == GATE_GROUP_PREFIX or key.startswith(f"{GATE_GROUP_PREFIX}-")):
            continue
        pid = gate_group_pid(current[key])
        if pid is None or pid_alive(pid):
            continue
        del current[key]; swept += 1
    if swept:
        try:
            atomic_write_text(file, json.dumps(current, indent=2) + "\n", mode=0o600)
        except OSError:
            return 0
    return swept
