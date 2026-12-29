"""Full extension composition: wire provider, commands, tools and lifecycle."""
from __future__ import annotations

import os
from typing import Any

from .runtime import Runtime, get_cwd, get_session_id
from pabp_slices.agent.provider import (register_provider, register_tools, resolve_provider_id,
                                   start_bridge_mcp, stop_bridge_mcp)
from pabp_slices.commands.router import register_agy_command
from pabp_slices.models.catalog import FALLBACK_MODELS, discover_agy_models
from pabp_slices.profile.paths import active_profile, resolve_agy_binary
from pabp_slices.turn.native_tools import WrapperReplay
from pabp_slices.turn.roundtrip import ToolRoundTrips


def _prepare_runtime(runtime: Runtime) -> None:
    runtime.load_config()
    if not isinstance(getattr(runtime, "replay", None), WrapperReplay):
        runtime.replay = WrapperReplay()
    if getattr(runtime, "round_trips", None) is None:
        runtime.round_trips = ToolRoundTrips()
    runtime.provider_id = resolve_provider_id()
    profile = active_profile(runtime.config)
    runtime.agy_bin = resolve_agy_binary(profile)


def _refresh_catalog(ext: Any, runtime: Runtime) -> list[Any]:
    binary = runtime.agy_bin
    entries = discover_agy_models(binary) if binary and os.path.exists(binary) else []
    runtime.model_entries = entries or list(FALLBACK_MODELS)
    register_provider(ext, runtime)
    return runtime.model_entries


def _wire_events(ext: Any, runtime: Runtime) -> None:
    on_event = getattr(ext, "on_event", None)
    if not callable(on_event):
        return
    event_consts = {}
    try:
        import pig_sdk
        for name in ("EVENT_SESSION_START", "SESSION_START", "EVENT_SESSION_SHUTDOWN", "SESSION_SHUTDOWN",
                     "EVENT_SESSION_BEFORE_COMPACT", "SESSION_BEFORE_COMPACT", "EVENT_SESSION_COMPACT", "SESSION_COMPACT"):
            if hasattr(pig_sdk, name):
                event_consts[name] = getattr(pig_sdk, name)
    except Exception:
        pass
    start_evt = event_consts.get("EVENT_SESSION_START") or event_consts.get("SESSION_START") or "session_start"
    shut_evt = event_consts.get("EVENT_SESSION_SHUTDOWN") or event_consts.get("SESSION_SHUTDOWN") or "session_shutdown"

    def on_start(ctx: Any = None, *a: Any, **k: Any) -> None:
        runtime.ctx = ctx
        try:
            runtime.cwd = get_cwd(ctx) or runtime.cwd
            runtime.session_id = get_session_id(ctx) or runtime.session_id
        except Exception:
            pass
        start_bridge_mcp(ext, runtime, ctx)

    def on_shutdown(ctx: Any = None, *a: Any, **k: Any) -> None:
        runtime.shutdown.set()
        stop_bridge_mcp(runtime)
        try:
            if getattr(runtime, "round_trips", None) is not None:
                runtime.round_trips.abort_all("bridge shutting down")
        except Exception:
            pass
        runtime.parked_turns.clear()
        for drv in list((getattr(runtime, "drivers", {}) or {}).values()):
            try:
                close = getattr(drv, "close", None)
                if callable(close):
                    close()
            except Exception:
                pass
        try:
            unregister = getattr(ext, "unregister_provider", None)
            if callable(unregister) and getattr(runtime, "provider_id", None):
                unregister(runtime.provider_id)
        except Exception:
            pass

    for evt, handler in ((start_evt, on_start), (shut_evt, on_shutdown)):
        try:
            on_event(evt, handler)
        except Exception:
            pass


def wire_extension(ext: Any, runtime: Runtime | None = None) -> Runtime:
    runtime = runtime or Runtime(ext)
    _prepare_runtime(runtime)
    runtime.refresh_catalog = lambda _profile: _refresh_catalog(ext, runtime)
    _refresh_catalog(ext, runtime)
    register_agy_command(ext, runtime)
    try:
        runtime.tools = register_tools(ext, runtime)
    except Exception:
        pass
    _wire_events(ext, runtime)
    try:
        setattr(ext, "runtime", runtime)
    except Exception:
        pass
    return runtime
