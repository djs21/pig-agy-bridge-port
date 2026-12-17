"""agy install command, auth message and UI setup offer."""
from __future__ import annotations

import os
import sys
from typing import Any, Callable

from .install_runner import run_installer
from .paths import resolve_agy_binary


def agy_install_command(platform: str | None = None) -> dict[str, Any]:
    plat = platform or ("win32" if sys.platform.startswith("win") else "linux")
    if plat == "win32":
        return {"command": "powershell.exe",
                "args": ["-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                         "irm https://antigravity.google/cli/install.ps1 | iex"]}
    return {"command": "bash", "args": ["-c",
            "t=$(mktemp) && trap 'rm -f \"$t\"' EXIT && curl -fsSL https://antigravity.google/cli/install.sh -o \"$t\" && bash \"$t\""]}


def agy_authentication_message() -> str:
    return "Run `agy` in your terminal and complete the Google sign-in. Restart pi afterwards."


def agy_install_command_string(spec: dict[str, Any]) -> str:
    return " ".join([spec["command"], *spec["args"]])


def install_agy_cli(*, platform: str | None = None,
                    run: Callable[[dict[str, Any], int], dict[str, Any]] | None = None,
                    verify: Callable[[], bool] | None = None,
                    timeout_ms: int = 600000) -> dict[str, Any]:
    spec = agy_install_command(platform)
    runner = run or run_installer
    try:
        result = runner(spec, timeout_ms)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    code = result.get("code")
    output = str(result.get("output") or "")
    if code != 0:
        return {"ok": False, "error": output or f"installer exited with code {code if code is not None else 'unknown'}"}
    check = verify or (lambda: is_agy_installed(resolve_agy_binary()))
    try:
        installed = bool(check())
    except Exception:
        installed = False
    if not installed:
        tail = "\n".join(output.splitlines()[-3:])
        msg = ("installer finished, but agy is not available in this pi process; set AGY_BIN to the "
               "binary path or add its directory to PATH, then restart pi")
        return {"ok": False, "error": msg + (f"\n{tail}" if tail else "")}
    return {"ok": True, "output": output}


def is_agy_installed(binary: str) -> bool:
    if not binary:
        return False
    if os.path.sep in binary or "/" in binary:
        return os.path.isfile(binary) and os.access(binary, os.X_OK)
    return any(os.access(os.path.join(part, binary), os.X_OK) for part in os.environ.get("PATH", "").split(os.pathsep) if part)


def create_agy_setup_offer(*, confirm: Callable[[str, str], bool],
                           notify: Callable[[str, str], None],
                           set_status: Callable[[str, str | None], None],
                           missing_message: Callable[[], str],
                           log: Callable[..., None] | None = None,
                           binary_override: str | None = None,
                           install: Callable[..., dict[str, Any]] | None = None) -> Callable[[], None]:
    state = {"offered": False, "in_flight": False}
    installer = install or install_agy_cli

    def offer() -> None:
        if state["in_flight"] or state["offered"]:
            return
        state["offered"] = True
        state["in_flight"] = True
        try:
            if binary_override:
                notify(f"AGY_BIN points to {binary_override}, which is missing or unsupported. "
                       "Fix or unset AGY_BIN. The official installer cannot change this override.", "warning")
                return
            spec = agy_install_command()
            cmd = agy_install_command_string(spec)
            approved = confirm("Antigravity CLI required",
                               f"Both engines require the agy CLI. Run Google's official installer now?\n\n{cmd}")
            if not approved:
                notify(missing_message(), "warning")
                return
            set_status("agy-install", "Installing Antigravity CLI…")
            result = installer()
            if not result.get("ok"):
                error = str(result.get("error") or "unknown error")
                if log:
                    log("agy-install", {"error": error}, "error")
                tail = "\n".join(error.splitlines()[-5:])[-600:]
                notify(f"Antigravity CLI installation failed: {tail}", "warning")
                return
            notify(f"Antigravity CLI installed. {agy_authentication_message()}", "info")
        except Exception as exc:
            if log:
                log("agy-install", {"error": str(exc)}, "error")
            notify(f"Antigravity CLI setup failed: {exc}\n{missing_message()}", "warning")
        finally:
            try:
                set_status("agy-install", None)
            except Exception:
                pass
            state["in_flight"] = False

    return offer
