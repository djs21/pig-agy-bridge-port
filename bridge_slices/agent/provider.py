"""Provider registration config and wiring helpers for the Pig extension."""
from __future__ import annotations

import os
import secrets
from typing import Any

from bridge_slices.mcp.catalog import bridged_pi_tools
from bridge_slices.models.catalog import FALLBACK_MODELS, to_pi_models
from bridge_slices.tools.ask_tool import register_ask_tool
from bridge_slices.tools.skills import register_activate_skill, scan_skills
from bridge_slices.tools.web_tools import register_web_tools
from bridge_slices.turn.stream_simple import create_stream_simple

DEFAULT_PROVIDER_ID = "antigravity"


def resolve_provider_id(env: dict[str, str] | None = None) -> str:
    e = os.environ if env is None else env
    candidate = (e.get("PI_AGY_PROVIDER_ID") or e.get("AGY_PROVIDER_ID") or "").strip()
    if candidate and all(c.isalnum() or c in "-_" for c in candidate):
        return candidate
    if candidate:
        return "".join(c for c in candidate if c.isalnum() or c in "-_") or DEFAULT_PROVIDER_ID
    return DEFAULT_PROVIDER_ID


def build_provider_config(runtime: Any) -> dict[str, Any]:
    provider_id = getattr(runtime, "provider_id", None) or DEFAULT_PROVIDER_ID
    entries = getattr(runtime, "model_entries", None) or FALLBACK_MODELS
    models = to_pi_models(entries, provider=provider_id)
    if not models:
        models = to_pi_models(FALLBACK_MODELS, provider=provider_id)
    runtime.catalog = models
    return {
        "name": provider_id,
        "api": "agy-bridge",
        "baseUrl": "agy-bridge://antigravity",
        "apiKey": "agy-bridge",
        "models": models,
        "streamSimple": create_stream_simple(runtime),
    }


def register_provider(ext: Any, runtime: Any) -> str | None:
    cfg = build_provider_config(runtime)
    register = getattr(ext, "register_provider", None)
    if not callable(register):
        return None
    declare = {k: v for k, v in cfg.items() if k != "name"}
    try:
        register(cfg["name"], declare)
        return cfg["name"]
    except TypeError:
        try:
            register(cfg["name"], declare)
            return cfg["name"]
        except Exception:
            return None
    except Exception:
        return None


def register_tools(ext: Any, runtime: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"ask": None, "web": [], "skills": None}
    try:
        out["ask"] = register_ask_tool(ext, runtime)
    except Exception:
        pass
    try:
        cfg = runtime.config
        bin_path = getattr(runtime, "agy_bin", None) or "agy"
        out["web"] = register_web_tools(ext, cfg, bin=bin_path) if cfg is not None else []
    except Exception:
        pass
    try:
        skills = scan_skills(agent_dir=None)
        out["skills"] = register_activate_skill(ext, skills)
    except Exception:
        pass
    return out


def start_bridge_mcp(ext: Any, runtime: Any, ctx: Any = None) -> Any:
    if getattr(runtime, "server_handle", None) is not None:
        return runtime.server_handle
    try:
        from bridge_slices.mcp.protocol import text_content
        from bridge_slices.mcp.server import start_mcp_server
        token = secrets.token_urlsafe(24)
        def list_tools() -> list[dict[str, Any]]:
            tools = []
            try:
                if ctx is not None and callable(getattr(ctx, "get_all_tools", None)):
                    tools = list(ctx.get_all_tools() or [])
            except Exception:
                tools = []
            if not tools:
                try:
                    tools = list(getattr(runtime, "bridge_tools_cache", []) or [])
                except Exception:
                    tools = []
            return tools
        def call_tool(name: str, args: dict[str, Any]) -> Any:
            try:
                tools = list(ctx.get_all_tools() or []) if ctx is not None else []
                names = {t.get("name") for t in tools if isinstance(t, dict)}
                if names and name not in names:
                    return text_content(f"Unknown tool: {name}", is_error=True)
                handler = getattr(ctx, "execute_tool", None) if ctx is not None else None
                if callable(handler):
                    return handler(name, args)
                for t in tools:
                    if isinstance(t, dict) and t.get("name") == name and callable(t.get("handler")):
                        return t["handler"](args)
                return text_content(f"Tool not executable in this host: {name}", is_error=True)
            except Exception as exc:
                return text_content(str(exc), is_error=True)
        handle = start_mcp_server(list_tools=list_tools, call_tool=call_tool, token=token)
        runtime.server_handle = handle
        runtime.mcp_token = token
        return handle
    except Exception:
        runtime.server_handle = None
        return None


def stop_bridge_mcp(runtime: Any) -> None:
    handle = getattr(runtime, "server_handle", None)
    if handle is None:
        return
    try:
        handle.stop()
    except Exception:
        pass
    runtime.server_handle = None
