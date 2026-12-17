"""Staged system-prompt carrier agent for the stream-json engine."""
from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

SYS_AGENT_PREFIX = "pi-bridge-sys-"
PI_OPENING = "running inside pi, a coding agent harness"
PI_OPENING_REWORDED = "running inside the pi coding agent harness"
PI_DOCS_INDEX_PREFIX = "- When asked about: extensions (docs/"
STALE_MS = 24 * 60 * 60 * 1000
_STAGED: dict[str, dict[str, str]] = {}


def _gemini_home() -> Path:
    env = os.environ
    if "AGY_GEMINI_HOME" in env:
        return Path(env["AGY_GEMINI_HOME"])
    profile = env.get("AGY_PROFILE")
    if profile:
        return Path.home() / "kontainer-config" / f"agy-{profile}" / ".gemini"
    return Path.home() / ".gemini"


def sysprompt_agents_root() -> Path:
    override = os.environ.get("AGY_AGENTS_ROOT")
    return Path(override) if override else _gemini_home() / "config" / "agents"


def carrier_scrub_info(body: str) -> dict[str, Any]:
    lines = (body or "").split("\n")
    kept = [line for line in lines if not line.startswith(PI_DOCS_INDEX_PREFIX)]
    kept_text = "\n".join(kept)
    return {"text": kept_text.replace(PI_OPENING, PI_OPENING_REWORDED),
            "opening": PI_OPENING in kept_text, "docsLine": len(kept) != len(lines)}


def carrier_safe_body(body: str) -> str:
    return carrier_scrub_info(body)["text"]


def sysprompt_agent_md(name: str, body: str) -> str:
    return "\n".join([
        "---", f"name: {name}",
        'description: "Pi bridge system-prompt carrier: pi operating instructions plus project AGENTS.md context"',
        "mainAgent: true", "model: inherit", "subagent: false", "agents: []", "tools:",
        "  - read_file", "  - edit_file", "  - write_file", "  - run_command", "  - manage_task", "  - search_web",
        "---", "", carrier_safe_body(body), "",
    ])


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def sweep_stale_agents(root: Path, now_ms: int | None = None, prefix: str = SYS_AGENT_PREFIX) -> int:
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    removed = 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        if not entry.name.startswith(prefix) or not entry.is_dir():
            continue
        try:
            pid_file = entry / ".pid"
            try:
                pid = int(pid_file.read_text().strip())
            except Exception:
                pid = 0
            mtime_ms = entry.stat().st_mtime * 1000
            if (pid and not _pid_alive(pid)) or now - mtime_ms > STALE_MS:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def stage_sysprompt_agent(body: str, *, agents_root: str | Path | None = None) -> str | None:
    try:
        root = Path(agents_root) if agents_root is not None else sysprompt_agents_root()
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]
        cached = _STAGED.get(digest)
        if cached and cached["root"] == str(root):
            return cached["name"]
        sweep_stale_agents(root)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        nonce = secrets.token_hex(4)
        name = f"{SYS_AGENT_PREFIX}{digest}-{os.getpid()}-{int(time.time()):x}-{nonce}"
        d = root / name
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        (d / ".pid").write_text(f"{os.getpid()}\n")
        try:
            os.chmod(d / ".pid", 0o600)
        except OSError:
            pass
        md = d / "agent.md"
        md.write_text(sysprompt_agent_md(name, body))
        try:
            os.chmod(md, 0o600)
        except OSError:
            pass
        _STAGED[digest] = {"root": str(root), "name": name, "dir": str(d)}
        return name
    except Exception:
        return None


def reset_sysprompt_agent_for_tests() -> None:
    _STAGED.clear()
