"""Read-only background task dashboard over agy conversation task logs."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

TASK_LOG_RE = re.compile(r"^task-(\d+)\.log$")
MAX_TASKS = 128
LSOFT_TIMEOUT_MS = 5000
PROC_SCAN_BUDGET_MS = 5000
LSOFT_CAP_BYTES = 1024 * 1024
TASK_TAIL_BYTES = 2048


def scan_agy_tasks(conversation_dir: str | Path) -> list[dict[str, Any]]:
    d = Path(conversation_dir) / ".system_generated" / "tasks"
    try:
        entries = list(d.iterdir())
    except OSError:
        return []
    tasks = []
    for entry in entries:
        if not entry.is_file():
            continue
        m = TASK_LOG_RE.match(entry.name)
        if not m:
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        tasks.append({"id": int(m.group(1)), "logPath": str(entry), "bytes": st.st_size,
                      "modifiedMs": st.st_mtime * 1000, "active": False, "livenessKnown": False})
    tasks.sort(key=lambda t: (t["modifiedMs"], t["id"]), reverse=True)
    return tasks[:MAX_TASKS]


def parse_lsof_owners(output: str) -> dict[str, set[int]]:
    owners: dict[str, set[int]] = {}
    pid: int | None = None
    for line in (output or "").splitlines():
        if line.startswith("p"):
            try:
                v = int(line[1:])
                pid = v if v > 0 else None
            except ValueError:
                pid = None
            continue
        if not line.startswith("n") or pid is None:
            continue
        file_path = line[1:]
        if not file_path:
            continue
        owners.setdefault(file_path, set()).add(pid)
    return owners


def _lsof_owners(log_paths: list[str], spawn_raw: Callable[[str, list[str], int, int], str]) -> str | None:
    if not log_paths:
        return ""
    try:
        return spawn_raw("lsof", ["-nP", "-Fpn", *log_paths], LSOFT_TIMEOUT_MS, LSOFT_CAP_BYTES)
    except Exception:
        return None


def _default_spawn_raw(cmd: str, args: list[str], timeout_ms: int, cap_bytes: int) -> str:
    proc = subprocess.Popen([cmd, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    try:
        out, _ = proc.communicate(timeout=timeout_ms / 1000.0)
    except subprocess.TimeoutExpired:
        proc.kill(); proc.communicate()
        raise RuntimeError(f"{cmd} timed out")
    if len(out.encode("utf-8")) > cap_bytes:
        proc.kill(); raise RuntimeError(f"{cmd} output cap exceeded")
    return out


def scan_proc_fd(log_paths: list[str], *, proc_root: str = "/proc", deadline_ms: int = PROC_SCAN_BUDGET_MS,
                 now: Callable[[], float] | None = None, self_pid: int | None = None) -> dict[str, Any]:
    now_fn = now or (lambda: time.time() * 1000)
    if not log_paths:
        return {"owners": {}}
    deadline = now_fn() + deadline_ms
    root = Path(proc_root)
    try:
        list((root / "self" / "fd").iterdir())
    except OSError:
        return {"unknown": "unreadable"}
    targets: dict[str, str] = {}
    for p in log_paths:
        try:
            targets[os.path.realpath(p)] = p
        except OSError:
            pass
    if not targets:
        return {"owners": {}}
    try:
        entries = list(root.iterdir())
    except OSError:
        return {"unknown": "unreadable"}
    owners: dict[str, set[int]] = {}
    readable_foreign = 0
    unreadable_foreign = 0
    pid_self = os.getpid() if self_pid is None else self_pid
    for entry in entries:
        if not entry.is_dir() or not entry.name.isdigit():
            continue
        if now_fn() > deadline:
            return {"unknown": "deadline"}
        is_self = entry.name == str(pid_self)
        fd_dir = entry / "fd"
        try:
            fds = list(fd_dir.iterdir())
            if not is_self:
                readable_foreign += 1
        except OSError as exc:
            if not is_self and getattr(exc, "errno", None) in (13, 1):
                unreadable_foreign += 1
            continue
        pid = int(entry.name)
        for fd in fds:
            if now_fn() > deadline:
                return {"unknown": "deadline"}
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            original = targets.get(target)
            if original:
                owners.setdefault(original, set()).add(pid)
    if unreadable_foreign > 0 and readable_foreign == 0:
        return {"unknown": "unreadable"}
    return {"owners": owners}


def native_owners(log_paths: list[str], *, platform: str | None = None, proc_root: str = "/proc",
                  spawn_raw: Callable[[str, list[str], int, int], str] | None = None,
                  deadline_ms: int = PROC_SCAN_BUDGET_MS, now: Callable[[], float] | None = None) -> dict[str, set[int]] | None:
    plat = platform or ("linux" if sys_platform().startswith("linux") else sys_platform())
    if plat == "linux":
        scan = scan_proc_fd(log_paths, proc_root=proc_root, deadline_ms=deadline_ms, now=now)
        if "owners" in scan:
            return scan["owners"]
        if scan.get("unknown") == "deadline":
            return None
    raw = _lsof_owners(log_paths, spawn_raw or _default_spawn_raw)
    return None if raw is None else parse_lsof_owners(raw)


def sys_platform() -> str:
    import sys
    return sys.platform


def list_agy_tasks(conversation_dir: str | Path, spawn_raw: Callable[[str, list[str], int, int], str] | None = None,
                   native: bool = True) -> list[dict[str, Any]]:
    tasks = scan_agy_tasks(conversation_dir)
    if not tasks:
        return tasks
    log_paths = [t["logPath"] for t in tasks]
    owners: dict[str, set[int]] | None
    if spawn_raw is not None:
        raw = _lsof_owners(log_paths, spawn_raw)
        owners = None if raw is None else parse_lsof_owners(raw)
    elif native:
        owners = native_owners(log_paths)
    else:
        owners = None
    for t in tasks:
        t["livenessKnown"] = owners is not None
        t["active"] = bool((owners or {}).get(t["logPath"]))
    return tasks


def tail_agy_task_log(log_path: str | Path, max_bytes: int = TASK_TAIL_BYTES) -> str:
    try:
        p = Path(log_path)
        size = p.stat().st_size
        with p.open("rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
            else:
                f.seek(0)
            return f.read().decode("utf-8", errors="replace")
    except Exception:
        return ""


def task_items(tasks: list[dict[str, Any]]) -> list[dict[str, str]]:
    out = []
    for t in tasks:
        tm = time.localtime(t.get("modifiedMs", 0) / 1000.0)
        stamp = time.strftime("%H:%M", tm)
        state = ("ACTIVE" if t.get("active") else "idle") if t.get("livenessKnown") else "liveness?"
        out.append({"value": str(t["id"]), "label": f"#{t['id']} · {state}",
                    "description": f"{human_bytes(t.get('bytes', 0))} · last write {stamp}"})
    return out


def human_bytes(n: int | float) -> str:
    n = float(n or 0)
    if n < 1024: return f"{int(n)}B"
    if n < 1024 * 1024: return f"{n / 1024:.1f}KB"
    return f"{n / (1024 * 1024):.1f}MB"
