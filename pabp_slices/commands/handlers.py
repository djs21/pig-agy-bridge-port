"""Non-toggle /agy subcommands: change/profile, tools, auth, clear, doctor, stop."""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

from pabp_kernel.config.load import load_config, save_config
from pabp_kernel.config.models import Config
from pabp_kernel.paths import config_path, sessions_path
from pabp_slices.commands.status import format_doctor, format_status
from pabp_slices.commands.toggles import apply_patch
from pabp_slices.profile.auth_state import antigravity_auth_metadata_paths, auth_error_message, has_antigravity_auth_metadata
from pabp_slices.profile.paths import active_profile, list_agy_profiles, resolve_agy_binary
from pabp_slices.profile.switch import switch_profile
from pabp_slices.tui.picker import pick_profile


def handle_change(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    raw = args[0] if args else None
    profiles = list_agy_profiles()
    current = active_profile(runtime.config)
    if raw is None and ctx is not None and callable(getattr(ctx, "select", None)) and callable(getattr(ctx, "has_ui", None)) and ctx.has_ui():
        raw = pick_profile(ctx, profiles, current)
        if raw is None:
            return {"ok": False, "message": "Profile switch cancelled.", "config": runtime.config}
    if raw is None:
        return {"ok": True, "config": runtime.config,
                "message": f"profile={current or 'default'}. available: {', '.join(profiles) or '(none)'}",
                "profiles": profiles}
    if raw not in ("off", "default"):
        from pabp_kernel.paths import sanitize_profile_name
        if sanitize_profile_name(raw) is None:
            return {"ok": False, "message": f"invalid profile name: {raw}", "config": runtime.config}
        if raw not in profiles:
            return {"ok": False, "message": f"Profile not found: {raw}. Available: {', '.join(profiles) or '(none)'}.",
                    "config": runtime.config}
    target = None if raw in ("off", "default") else raw
    recycle = getattr(runtime, "recycle_backend", None)
    refresh = getattr(runtime, "refresh_catalog", None)
    res = switch_profile(target, recycle_backend=recycle if callable(recycle) else None,
                         refresh_catalog=refresh if callable(refresh) else None,
                         current_model_id=getattr(runtime, "current_model", None))
    if not res.ok:
        return {"ok": False, "message": f"Profile switch failed: {res.error}", "config": runtime.config}
    runtime.config = load_config()
    msg = f"Switched Antigravity profile to {res.profile or 'default'}."
    if res.model_changed and res.model_id:
        msg += f" Model switched to {res.model_id}."
    if res.error:
        msg += f" Warning: {res.error}"
    return {"ok": True, "message": msg, "config": runtime.config, "profile": res.profile}


def handle_quota(runtime: Any) -> dict[str, Any]:
    from pabp_slices.profile.quota import fetch_agy_quota, format_agy_quota_report
    from pabp_slices.profile.usage import fetch_profile_quota, format_profile_quota

    profile = active_profile(runtime.config)
    if profile:
        result = fetch_profile_quota(profile)
        return {"ok": bool(result["buckets"]), "config": runtime.config,
                "message": format_profile_quota(result, profile)}
    report = fetch_agy_quota(resolve_agy_binary())
    return {"ok": report is not None, "config": runtime.config,
            "message": format_agy_quota_report(report) if report else "agy /usage failed for the default profile"}


def handle_tools(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    all_tools: list[Any] = []
    active: list[str] = []
    if ctx is not None:
        try:
            all_tools = list(ctx.get_all_tools() or [])
        except Exception:
            all_tools = []
        try:
            active = list(ctx.get_active_tools() or [])
        except Exception:
            active = []
    names = []
    for tool in all_tools:
        name = tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", None)
        if isinstance(name, str):
            names.append(name)
    if args and args[0].lower() in ("on", "off"):
        on = args[0].lower() == "on"
        if ctx is not None and callable(getattr(ctx, "set_active_tools", None)):
            hidden = getattr(runtime, "disabled_tools", None)
            if not isinstance(hidden, set):
                hidden = set()
                runtime.disabled_tools = hidden
            if on:
                suspended = getattr(runtime, "_tools_suspended", None)
                if isinstance(suspended, list) and suspended:
                    active = list(suspended)
                else:
                    active = [n for n in active if n not in hidden]
                hidden.clear()
                runtime._tools_suspended = []
            else:
                runtime._tools_suspended = list(active)
                hidden.update(active)
                active = []
            try:
                ctx.set_active_tools(active)
            except Exception:
                pass
        return {"ok": True, "config": runtime.config,
                "message": f"bridge tools {'enabled' if on else 'disabled'} for this session."}
    shown = active or names
    return {"ok": True, "config": runtime.config,
            "message": f"Active Pi tools ({len(shown)}): {', '.join(shown) or '(none)'}. Session-only changes reset on reload."}


def handle_auth(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    meta = has_antigravity_auth_metadata()
    paths = antigravity_auth_metadata_paths()
    binary = resolve_agy_binary(active_profile(runtime.config))
    detail = [f"agy: {binary} ({'found' if shutil.which(str(binary)) or Path(str(binary)).exists() else 'not found'})",
              f"auth metadata: {'present' if meta else 'missing'} ({len(paths)} checked paths)"]
    if not meta:
        detail.append(auth_error_message())
    return {"ok": True, "config": runtime.config, "message": "\n".join(detail)}


def handle_clear(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    cleared = 0
    stores = getattr(runtime, "stores", None)
    if isinstance(stores, dict):
        for store in stores.values():
            try:
                cleared += store.clear_all()
            except Exception:
                pass
    drivers = getattr(runtime, "drivers", None)
    if isinstance(drivers, dict):
        for driver in list(drivers.values()):
            try:
                close = getattr(driver, "close", None)
                if callable(close):
                    close()
            except Exception:
                pass
        drivers.clear()
    return {"ok": True, "config": runtime.config,
            "message": f"Cleared {cleared} Antigravity session binding(s) and rotated backends."}


def collect_doctor_checks(runtime: Any, *, live: bool = False, binary: str | None = None) -> dict[str, Any]:
    cfg = runtime.config
    profile = active_profile(cfg)
    bin_path = binary or resolve_agy_binary(profile)
    resolved = shutil.which(str(bin_path)) or (str(bin_path) if Path(str(bin_path)).exists() else None)
    checks: dict[str, Any] = {
        "config": {"status": "ok", "detail": str(config_path())},
        "engine": {"status": "ok", "detail": f"{cfg.engine}, mode={cfg.mode}"},
        "profile": {"status": "ok", "detail": profile or "default"},
        "binary": {"status": "ok" if resolved else "warn", "detail": resolved or f"{bin_path} not found"},
        "auth": {"status": "ok" if has_antigravity_auth_metadata() else "warn",
                 "detail": "metadata present" if has_antigravity_auth_metadata() else "no auth metadata found"},
        "sessions": {"status": "ok", "detail": str(sessions_path())},
        "readonly": {"status": "ok" if not cfg.read_only else "warn",
                     "detail": "enabled (provider turns refused)" if cfg.read_only else "off"},
    }
    warnings = list(getattr(runtime, "config_warnings", []) or [])
    if warnings:
        checks["configWarnings"] = {"status": "warn", "detail": "; ".join(warnings)}
    if live and resolved:
        try:
            from pabp_slices.profile.version import check_agy_cli_version
            version = check_agy_cli_version(resolved)
            checks["version"] = {"status": "ok" if version.get("status") == "ok" else "warn",
                                "detail": version.get("version") or version.get("status", "unknown")}
        except Exception as exc:
            checks["version"] = {"status": "warn", "detail": str(exc)}
    return checks


def handle_doctor(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    live = any(a in ("--live", "live") for a in args)
    checks = collect_doctor_checks(runtime, live=live, binary=getattr(runtime, "agy_bin", None))
    return {"ok": True, "config": runtime.config, "message": format_doctor(checks), "checks": checks}


def handle_stop(runtime: Any, prefix: str | None = None) -> dict[str, Any]:
    stopped = []
    drivers = getattr(runtime, "drivers", None)
    if isinstance(drivers, dict):
        for key, driver in list(drivers.items()):
            if prefix and prefix not in str(key):
                continue
            active = getattr(driver, "active_handle", None) or getattr(driver, "_active", None)
            if active is None:
                continue
            try:
                cancel = getattr(driver, "cancel_active", None) or getattr(driver, "cancel", None)
                if callable(cancel):
                    cancel()
                    stopped.append(str(key))
            except Exception:
                pass
    queue = getattr(runtime, "turn_queue", None)
    if queue is not None and hasattr(queue, "abort_all"):
        try:
            queue.abort_all()
        except Exception:
            pass
    if stopped:
        msg = f"Aborted active Antigravity turn(s): {', '.join(stopped)}"
    else:
        msg = "No active Antigravity turn to stop."
    return {"ok": True, "config": runtime.config, "message": msg, "stopped": stopped}


def _conversation_dir_for(runtime: Any, args: list[str]) -> tuple[str | None, str | None]:
    conv_id = args[0] if args and not args[0].startswith("-") else None
    if conv_id is None:
        conv_id = (getattr(runtime, "active_conversation_id", None)
                   or getattr(runtime, "last_conversation_id", None))
    if not conv_id:
        return None, "no active Antigravity conversation id; pass /agy artifacts <conversationId>"
    from pabp_kernel.paths import agy_conversation_dir
    return str(agy_conversation_dir(active_profile(getattr(runtime, "config", None)), str(conv_id))), None


def handle_artifacts(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    action = args[0].lower() if args else ("browser" if ctx is not None and callable(getattr(ctx, "has_ui", None)) and getattr(ctx, "has_ui", lambda: False)() else "list")
    rest = args[1:]
    if action == "browser":
        from pabp_slices.tui.browsers import artifacts_browser_dispatch
        conv_args = rest
        conv_dir, err = _conversation_dir_for(runtime, conv_args)
        if err:
            return {"ok": False, "config": runtime.config, "message": err}
        result = artifacts_browser_dispatch(ctx, conv_dir)
        return {"ok": True, "config": runtime.config, "message": str(result), "result": result}
    conv_rest = rest[1:] if action == "open" else rest
    conv_dir, err = _conversation_dir_for(runtime, conv_rest)
    if err:
        return {"ok": False, "config": runtime.config, "message": err}
    from pabp_slices.tools.artifacts import artifact_open_command, list_agy_artifacts
    artifacts = list_agy_artifacts(conv_dir)
    if action == "list":
        if not artifacts:
            return {"ok": True, "config": runtime.config, "message": "No Antigravity artifacts found for this conversation.", "artifacts": []}
        lines = [f"  [{i}] {a['name']} ({a['kind']}, {a['mediaType']}, {a['bytes']}B)" for i, a in enumerate(artifacts)]
        return {"ok": True, "config": runtime.config,
                "message": f"Antigravity artifacts ({len(artifacts)}):\n" + "\n".join(lines), "artifacts": artifacts}
    if action == "open":
        if not rest:
            return {"ok": False, "config": runtime.config, "message": "Usage: /agy artifacts open <name|index> [conversationId]"}
        target = rest[0]
        artifact = None
        if target.isdigit() and int(target) < len(artifacts):
            artifact = artifacts[int(target)]
        else:
            artifact = next((a for a in artifacts if a["name"] == target), None)
        if artifact is None:
            return {"ok": False, "config": runtime.config, "message": f"artifact not found: {target}"}
        opener = artifact_open_command()
        if opener is None:
            return {"ok": False, "config": runtime.config, "message": f"No OS opener available; path: {artifact['absolutePath']}"}
        import subprocess
        try:
            subprocess.Popen([opener["cmd"], artifact["absolutePath"]], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as exc:
            return {"ok": False, "config": runtime.config, "message": f"Open failed: {exc}; path: {artifact['absolutePath']}"}
        return {"ok": True, "config": runtime.config, "message": f"Opened {artifact['name']}", "artifact": artifact}
    return {"ok": False, "config": runtime.config, "message": f"Unknown artifacts action '{action}'. Use list|open|browser."}


def handle_tasks(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    action = args[0].lower() if args else "list"
    rest = args[1:]
    if action == "browser":
        from pabp_slices.tui.browsers import tasks_browser_dispatch
        conv_dir, err = _conversation_dir_for(runtime, rest)
        if err:
            return {"ok": False, "config": runtime.config, "message": err}
        result = tasks_browser_dispatch(ctx, conv_dir)
        return {"ok": True, "config": runtime.config, "message": str(result), "result": result}
    conv_rest = rest[1:] if action == "tail" else rest
    conv_dir, err = _conversation_dir_for(runtime, conv_rest)
    if err:
        return {"ok": False, "config": runtime.config, "message": err}
    from pabp_slices.tools.tasks import list_agy_tasks, tail_agy_task_log
    tasks = list_agy_tasks(conv_dir)
    if action == "list":
        if not tasks:
            return {"ok": True, "config": runtime.config, "message": "No Antigravity background tasks for this conversation.", "tasks": []}
        lines = []
        for t in tasks:
            state = ("ACTIVE" if t["active"] else "idle") if t["livenessKnown"] else "liveness?"
            lines.append(f"  #{t['id']} · {state} · {t['bytes']}B · {t['logPath']}")
        notice = "" if all(t["livenessKnown"] for t in tasks) else "\n(lsof not found; liveness unknown)"
        return {"ok": True, "config": runtime.config,
                "message": f"Antigravity tasks ({len(tasks)}):\n" + "\n".join(lines) + notice, "tasks": tasks}
    if action == "tail":
        if not rest or not rest[0].lstrip("#").isdigit():
            return {"ok": False, "config": runtime.config, "message": "Usage: /agy tasks tail <task-id> [conversationId]"}
        tid = int(rest[0].lstrip("#"))
        task = next((t for t in tasks if t["id"] == tid), None)
        if task is None:
            return {"ok": False, "config": runtime.config, "message": f"task not found: {tid}"}
        tail = tail_agy_task_log(task["logPath"])
        text = f"--- task-{tid} ({task['logPath']}) ---\n{tail or '(empty log)'}"
        return {"ok": True, "config": runtime.config, "message": text, "tail": tail, "task": task}
    return {"ok": False, "config": runtime.config, "message": f"Unknown tasks action '{action}'. Use list|tail|browser."}
