"""agy CLI version gate and --gemini_dir capability probe."""
from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any

from bridge_kernel.process import run_bounded

MIN_AGY_VERSION = "1.1.22"
MIN_AGY_ACP_VERSION = "1.5.3"
MIN_GEMINI_DIR_VERSION = "1.5.8"
VERSION_TIMEOUT_MS = 5000

_VERSION_CACHE: dict[str, dict[str, Any]] = {}
_PROBE_CACHE: dict[str, dict[str, Any]] = {}


def agy_update_message(version: str, floor: str) -> str:
    return (
        f"agy {version} is too old for this engine; run `agy update` in a terminal "
        f"to upgrade to {floor} or newer (the official installer cannot upgrade an existing install)."
    )


def parse_agy_version_triple(text: str) -> str | None:
    match = re.search(r"\d+\.\d+\.\d+", text or "")
    return match.group(0) if match else None


def compare_version_tuples(a: str, b: str) -> int:
    pa = [int(x) for x in a.split(".") if x.isdigit()] + [0, 0, 0]
    pb = [int(x) for x in b.split(".") if x.isdigit()] + [0, 0, 0]
    for i in range(3):
        diff = pa[i] - pb[i]
        if diff:
            return diff
    return 0


def agy_version_verdict(raw: str, floor: str = MIN_AGY_VERSION) -> dict[str, Any]:
    if re.search(r"\b(dev|head|development)\b", raw or "", re.IGNORECASE):
        return {"status": "development", "version": "dev", "raw": raw}
    triple = parse_agy_version_triple(raw)
    if not triple:
        return {"status": "invalid", "raw": raw}
    if compare_version_tuples(triple, floor) < 0:
        return {"status": "unsupported", "version": triple, "raw": raw}
    return {"status": "ok", "version": triple, "raw": raw}


def check_agy_cli_version(binary: str = "agy", timeout_ms: int = VERSION_TIMEOUT_MS) -> dict[str, Any]:
    cached = _VERSION_CACHE.get(binary)
    if cached is not None:
        return dict(cached)
    try:
        result = run_bounded([binary, "--version"], timeout=max(0.05, timeout_ms / 1000.0), max_output=4096)
    except (OSError, ValueError):
        verdict = {"status": "unavailable", "raw": ""}
    else:
        if result.timed_out:
            verdict = {"status": "unavailable", "raw": result.stdout[:4096]}
        else:
            verdict = agy_version_verdict(result.stdout[:4096])
    _VERSION_CACHE[binary] = verdict
    return dict(verdict)


def reset_agy_version_cache() -> None:
    _VERSION_CACHE.clear()


def resolve_stream_home_mode(engine: str, agents_root_override: bool,
                             probe: dict[str, Any] | None) -> str:
    if engine != "stream-json":
        return "legacy"
    if agents_root_override:
        return "override-skip"
    return "isolated" if probe and probe.get("supported") else "legacy"


def probe_gemini_dir_flag(binary: str = "agy", tmp_root: str | None = None,
                          watchdog_ms: int = VERSION_TIMEOUT_MS,
                          env: dict[str, str] | None = None) -> dict[str, Any]:
    cached = _PROBE_CACHE.get(binary)
    if cached is not None:
        return dict(cached)
    import os
    try:
        tmp_dir = tempfile.mkdtemp(prefix="agy-geminidir-probe-", dir=tmp_root)
    except OSError:
        return {"supported": False, "unverifiedVersion": False, "detail": "spawn-failure"}
    try:
        merged_env = os.environ.copy()
        if env:
            merged_env.update(env)
        try:
            result = run_bounded([binary, "--gemini_dir", tmp_dir, "--version"],
                                 timeout=max(0.05, watchdog_ms / 1000.0), env=merged_env, max_output=4096)
        except (OSError, ValueError):
            probe = {"supported": False, "unverifiedVersion": False, "detail": "spawn-failure"}
        else:
            if result.status == 0 and not result.timed_out:
                verdict = agy_version_verdict(result.stdout)
                if verdict["status"] == "development":
                    probe = {"supported": True, "version": "dev", "unverifiedVersion": True}
                else:
                    version = verdict.get("version")
                    unverified = (not version) or compare_version_tuples(version, MIN_GEMINI_DIR_VERSION) > 0
                    probe = {"supported": True, "unverifiedVersion": unverified}
                    if version:
                        probe["version"] = version
            elif "not defined" in result.stderr:
                probe = {"supported": False, "unverifiedVersion": False, "detail": "refused"}
            elif result.timed_out:
                probe = {"supported": False, "unverifiedVersion": False, "detail": "timeout"}
            else:
                probe = {"supported": False, "unverifiedVersion": False, "detail": "spawn-failure"}
    finally:
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)
    _PROBE_CACHE[binary] = probe
    return dict(probe)


def reset_gemini_dir_probe_cache() -> None:
    _PROBE_CACHE.clear()


def describe_agy_version_check(check: dict[str, Any]) -> str:
    status = check.get("status")
    if status == "ok":
        return check.get("version") or "ok"
    if status == "unsupported":
        return f"{check.get('version')} TOO OLD"
    if status == "development":
        return "development build"
    if status == "invalid":
        return "unreadable version output"
    return "could not run --version"
