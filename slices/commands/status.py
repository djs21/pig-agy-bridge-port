"""Concise /agy status formatting."""
from __future__ import annotations

from typing import Any


def _cfg_value(cfg: Any, attr: str, default: Any = None) -> Any:
    if isinstance(cfg, dict):
        return cfg.get(attr, default)
    return getattr(cfg, attr, default)


def format_status(cfg: Any, *, profile: str | None = None, engine: str | None = None,
                  model: str | None = None, thinking: str | None = None,
                  quota: str | None = None) -> str:
    engine_val = engine or _cfg_value(cfg, "engine", "acp")
    profile_val = profile if profile is not None else _cfg_value(cfg, "profile")
    model_val = model or _cfg_value(cfg, "default_model", _cfg_value(cfg, "defaultModel", "gemini-4-hydrogen"))
    think_val = thinking or _cfg_value(cfg, "default_thinking", _cfg_value(cfg, "defaultThinking", "medium"))
    acp = _cfg_value(cfg, "acp", {})
    usage_est = acp.get("usageEstimate", "estimate") if isinstance(acp, dict) else getattr(acp, "usage_estimate", "estimate")
    timeout = _cfg_value(cfg, "turn_timeout_min", _cfg_value(cfg, "turnTimeoutMin", 0))
    bridge = _cfg_value(cfg, "bridge_tools", _cfg_value(cfg, "bridgeTools", "all"))
    mode = _cfg_value(cfg, "mode", "accept-edits")
    digest = _cfg_value(cfg, "digest", True)
    lines = [
        f"engine={engine_val} profile={profile_val or 'default'} mode={mode}",
        f"model={model_val} thinking={think_val} timeout={timeout}min",
        f"bridgeTools={bridge} digest={'on' if digest else 'off'} usageEstimate={usage_est}",
    ]
    if quota:
        lines.append(quota)
    return "\n".join(lines)


def format_help() -> str:
    return "\n".join([
        "/agy — Antigravity bridge control",
        "  /agy status | doctor | auth | clear | help",
        "  /agy bridge <none|mcp|all|codemode>",
        "  /agy tools [on|off] | web <on|off> | ask <on|off>",
        "  /agy engine <acp|stream-json> | change [profile|off]",
        "  /agy model <name> | thinking <low|medium|high|xhigh> | timeout <min>",
        "  /agy mode <accept-edits|plan> | mode plan is refused (review-only is not enforced)",
        "  /agy digest <on|off> | handoff <digest|sync> | background <on|off>",
        "  /agy readonly <on|off> | skip-permissions <on|off> | lean <on|off>",
        "/agy-stop — abort the active Antigravity turn",
    ])


def format_doctor(checks: dict[str, Any]) -> str:
    lines = ["Antigravity bridge doctor:"]
    for name, value in checks.items():
        if isinstance(value, dict):
            state = value.get("status", "info")
            detail = value.get("detail", "")
            lines.append(f"  {name}: {state}" + (f" — {detail}" if detail else ""))
        else:
            lines.append(f"  {name}: {value}")
    return "\n".join(lines)
