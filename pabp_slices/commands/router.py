"""Top-level /agy and /agy-stop command router."""
from __future__ import annotations

from typing import Any, Callable

from pabp_slices.commands import handlers, toggles
from pabp_slices.commands.parser import parse_command_args, parse_stop_args
from pabp_slices.commands.status import format_help


def _handlers() -> dict[str, Callable[[Any, list[str], Any], dict[str, Any]]]:
    return {
        "status": toggles.handle_status,
        "help": lambda rt, args, ctx: {"ok": True, "config": rt.config, "message": format_help()},
        "doctor": handlers.handle_doctor,
        "auth": handlers.handle_auth,
        "clear": handlers.handle_clear,
        "bridge": toggles.handle_bridge,
        "tools": handlers.handle_tools,
        "web": toggles.handle_web,
        "ask": toggles.handle_ask,
        "engine": toggles.handle_engine,
        "change": handlers.handle_change,
        "model": toggles.handle_model,
        "thinking": toggles.handle_thinking,
        "timeout": toggles.handle_timeout,
        "mode": toggles.handle_mode,
        "digest": toggles.handle_digest,
        "handoff": toggles.handle_handoff,
        "background": toggles.handle_background,
        "readonly": toggles.handle_readonly,
        "skip-permissions": toggles.handle_skip_permissions,
        "lean": toggles.handle_lean,
        "artifacts": handlers.handle_artifacts,
        "tasks": handlers.handle_tasks,
    }


def dispatch_command(runtime: Any, raw_args: str | None, ctx: Any = None) -> dict[str, Any]:
    parsed = parse_command_args(raw_args)
    sub = parsed["subcommand"]
    if sub == "stop":
        return handlers.handle_stop(runtime, parsed["rest"] or None)
    if sub in ("usage", "quota"):
        fetcher = getattr(runtime, "quota_summary", None)
        if callable(fetcher):
            try:
                return {"ok": True, "config": runtime.config, "message": str(fetcher(parsed["args"]))}
            except Exception as exc:
                return {"ok": False, "config": runtime.config, "message": f"quota check failed: {exc}"}
        return {"ok": False, "config": runtime.config, "message": "quota summary is not available in this context"}
    handler = _handlers().get(sub)
    if handler is None:
        return {"ok": False, "config": runtime.config,
                "message": f"Unknown /agy subcommand '{sub}'. Run /agy help."}
    return handler(runtime, parsed["args"], ctx)


def dispatch_stop_command(runtime: Any, raw_args: str | None, ctx: Any = None) -> dict[str, Any]:
    parsed = parse_stop_args(raw_args)
    return handlers.handle_stop(runtime, parsed["prefix"])


def register_agy_command(ext: Any, runtime: Any, ctx_provider: Callable[[], Any] | None = None) -> None:
    """Register /agy and /agy-stop on the PiG extension."""
    def _normalize(ctx: Any, args: Any) -> tuple[Any, Any]:
        # PiG SDK invokes command handlers as handler(ctx, args). Keep accepting
        # the legacy (args, ctx) order used by older fakes/tests.
        if isinstance(ctx, str) or ctx is None:
            if not isinstance(args, str):
                return args, ctx or ""
        return ctx, args

    def on_agy(ctx: Any, args: Any = "") -> Any:
        ctx, args = _normalize(ctx, args)
        result = dispatch_command(runtime, args or "", ctx)
        if ctx is not None and callable(getattr(ctx, "notify", None)):
            try:
                ctx.notify(result["message"], "info" if result.get("ok") else "error")
            except Exception:
                pass
        return result["message"]

    def on_agy_stop(ctx: Any, args: Any = "") -> Any:
        ctx, args = _normalize(ctx, args)
        result = dispatch_stop_command(runtime, args or "", ctx)
        if ctx is not None and callable(getattr(ctx, "notify", None)):
            try:
                ctx.notify(result["message"], "info")
            except Exception:
                pass
        return result["message"]

    ext.command("agy", "Control the Antigravity bridge", on_agy)
    ext.command("agy-stop", "Stop the active Antigravity turn", on_agy_stop)
