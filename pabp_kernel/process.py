"""Subprocess helpers: detached spawn, process-group terminate, bounded run."""
from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable


@dataclass
class ProcessResult:
    status: int
    stdout: str
    stderr: str
    timed_out: bool = False


def spawn_detached(args: list[str], *, cwd: str | Path | None = None,
                   env: dict[str, str] | None = None, merge_stderr: bool = False,
                   text: bool = True) -> subprocess.Popen:
    """Spawn without a shell in its own session (no controlling tty)."""
    if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args):
        raise ValueError("args must be a non-empty list of strings")
    merged = os.environ.copy()
    if env:
        merged.update(env)
    kwargs: dict[str, Any] = {
        "cwd": str(cwd) if cwd is not None else None,
        "env": merged,
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT if merge_stderr else subprocess.PIPE,
        "start_new_session": os.name != "nt",
        "text": text,
        "bufsize": 1,
    }
    return subprocess.Popen(list(args), **kwargs)


def kill_process_tree(proc: subprocess.Popen, sig: int = signal.SIGKILL) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name != "nt" and proc.pid:
            os.killpg(os.getpgid(proc.pid), sig)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def terminate_process(proc: subprocess.Popen, grace: float = 1.5) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        return
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        kill_process_tree(proc, signal.SIGKILL)
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass


def wait_for_pid_exit(pid: int | None, budget_ms: int = 2000) -> bool:
    if not pid or pid <= 0:
        return True
    deadline = time.monotonic() + max(0, budget_ms) / 1000.0
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        time.sleep(0.05)
    try:
        os.kill(pid, 0)
        return False
    except ProcessLookupError:
        return True
    except PermissionError:
        return False


def is_pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def run_bounded(args: list[str], *, cwd: str | Path | None = None,
                env: dict[str, str] | None = None, timeout: float = 10.0,
                max_output: int = 1024 * 1024, on_start: Callable[[subprocess.Popen], None] | None = None,
                input_text: str | None = None) -> ProcessResult:
    proc = spawn_detached(args, cwd=cwd, env=env, merge_stderr=False)
    if on_start is not None:
        on_start(proc)
    try:
        out, err = proc.communicate(input=input_text, timeout=timeout)
        return ProcessResult(proc.returncode or 0, (out or "")[:max_output], (err or "")[:max_output])
    except subprocess.TimeoutExpired:
        kill_process_tree(proc)
        try:
            out, err = proc.communicate(timeout=1.0)
        except Exception:
            out, err = "", ""
        return ProcessResult(-1, (out or "")[:max_output], (err or "")[:max_output], timed_out=True)


def sweep_stale_paths(paths: Iterable[str | Path], *, max_age_s: float = 86400.0,
                      owner_pid: int | None = None, now: float | None = None) -> list[Path]:
    """Remove stale temp paths; never remove entries owned by a live PID."""
    current = time.time() if now is None else now
    removed: list[Path] = []
    for raw in paths:
        p = Path(raw)
        try:
            if not p.exists():
                continue
            if owner_pid is not None and is_pid_alive(owner_pid):
                continue
            if current - p.stat().st_mtime > max_age_s:
                if p.is_dir():
                    import shutil
                    shutil.rmtree(p)
                else:
                    p.unlink()
                removed.append(p)
        except OSError:
            continue
    return removed
