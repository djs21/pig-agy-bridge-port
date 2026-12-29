"""Engine/profile TUI pickers with headless fallback."""
from __future__ import annotations

from typing import Any, Callable, Iterable


def is_interactive(ctx: Any) -> bool:
    try:
        return bool(ctx.has_ui())
    except Exception:
        return False


def pick_engine(ctx: Any, current: str = "acp") -> str | None:
    options = ["acp", "stream-json"]
    if not is_interactive(ctx) or not callable(getattr(ctx, "select", None)):
        return None
    try:
        return ctx.select(f"Antigravity engine (current: {current})", options)
    except Exception:
        return None


def pick_profile(ctx: Any, profiles: Iterable[str], current: str | None = None) -> str | None:
    options = ["off"] + list(profiles)
    if not is_interactive(ctx) or not callable(getattr(ctx, "select", None)):
        return None
    try:
        label = f"Antigravity profile (current: {current or 'default'})"
        selected = ctx.select(label, options)
        if isinstance(selected, tuple):
            value, ok = selected
            selected = value if ok else None
        return selected if isinstance(selected, str) and selected in options else None
    except Exception:
        return None


def run_engine_picker(ctx: Any, runtime: Any) -> dict[str, Any]:
    picked = pick_engine(ctx, getattr(runtime.config, "engine", "acp"))
    if picked is None:
        return {"ok": False, "config": runtime.config,
                "message": f"Engine change requires a TUI picker; use /agy engine <acp|stream-json> (current: {getattr(runtime.config, 'engine', 'acp')})."}
    from pabp_slices.commands.toggles import apply_patch
    result = apply_patch(runtime, {"engine": picked})
    result["message"] = f"engine={picked}. Restart pi for the engine change to take effect."
    return result


def run_profile_picker(ctx: Any, runtime: Any, profiles: Iterable[str]) -> dict[str, Any]:
    from pabp_slices.profile.paths import active_profile
    current = active_profile(getattr(runtime, "config", None))
    picked = pick_profile(ctx, list(profiles), current)
    if picked is None:
        return {"ok": False, "config": runtime.config,
                "message": "Profile change requires a profile name (e.g. /agy change <profile>) or a TUI picker."}
    from pabp_slices.commands.handlers import handle_change
    return handle_change(runtime, [picked], ctx)


def status_key_text(runtime: Any) -> str | None:
    """Short footer text for the bridge status key, or None when idle."""
    drivers = getattr(runtime, "drivers", None)
    if isinstance(drivers, dict):
        for driver in drivers.values():
            if getattr(driver, "_active", None) is not None:
                return "agy: working"
    return None


def refresh_status(ctx: Any, runtime: Any) -> None:
    from pabp_kernel.runtime import set_status
    text = status_key_text(runtime)
    cfg = getattr(runtime, "config", None)
    engine = getattr(cfg, "engine", "acp")
    if text is None:
        text = f"agy: {engine} idle"
    set_status(ctx, "agy", text)
