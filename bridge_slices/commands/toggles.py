"""Runtime config toggle handlers and validation for /agy."""
from __future__ import annotations

from typing import Any

from bridge_kernel.config.load import load_config, save_config
from bridge_kernel.config.models import BRIDGE_TOOLS, ENGINES, HANDOFF_MODES, MAX_TURN_CAP_MIN, THINKING_TIERS
from bridge_slices.commands.status import format_status

BOOL_TRUE = {"on", "true", "1", "yes", "enable", "enabled"}
BOOL_FALSE = {"off", "false", "0", "no", "disable", "disabled"}


def parse_toggle(raw: str | None) -> bool | None:
    if raw is None:
        return None
    value = raw.strip().lower()
    if value in BOOL_TRUE:
        return True
    if value in BOOL_FALSE:
        return False
    return None


def apply_patch(runtime: Any, patch: dict[str, Any]) -> dict[str, Any]:
    cfg = save_config(patch)
    runtime.config = cfg
    runtime.config_warnings = list(getattr(cfg, "parse_warnings", []))
    return {"ok": True, "message": f"Saved {', '.join(sorted(patch))}.", "config": cfg}


_CONFIG_KEYS = {
    "web_tools": "webTools", "ask_tool": "askTool", "background_watch": "backgroundWatch",
    "digest": "digest", "read_only": "readOnly", "skip_permissions": "skipPermissions",
}


def _toggle(runtime: Any, key: str, raw: str | None, label: str) -> dict[str, Any]:
    if raw is None:
        current = getattr(runtime.config, key, False)
        return {"ok": True, "message": f"{label} is {'on' if current else 'off'}.", "config": runtime.config}
    value = parse_toggle(raw)
    if value is None:
        return {"ok": False, "message": f"Usage: /agy {label.lower()} <on|off>", "config": runtime.config}
    return apply_patch(runtime, {_CONFIG_KEYS.get(key, key): value})


def handle_web(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    return _toggle(runtime, "web_tools", args[0] if args else None, "web")


def handle_ask(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    return _toggle(runtime, "ask_tool", args[0] if args else None, "ask")


def handle_background(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    return _toggle(runtime, "background_watch", args[0] if args else None, "background")


def handle_digest(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    return _toggle(runtime, "digest", args[0] if args else None, "digest")


def handle_readonly(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    return _toggle(runtime, "read_only", args[0] if args else None, "readonly")


def handle_skip_permissions(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    return _toggle(runtime, "skip_permissions", args[0] if args else None, "skip-permissions")


def handle_lean(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    if not args:
        current = getattr(getattr(runtime.config, "acp", None), "lean_agent_opt_in", False)
        return {"ok": True, "message": f"lean is {'on' if current else 'off'}.", "config": runtime.config}
    value = parse_toggle(args[0])
    if value is None:
        return {"ok": False, "message": "Usage: /agy lean <on|off>", "config": runtime.config}
    return apply_patch(runtime, {"acp": {"leanAgentOptIn": value}})


def handle_bridge(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    if not args:
        return {"ok": True, "message": f"bridgeTools={runtime.config.bridge_tools}", "config": runtime.config}
    mode = args[0].lower()
    if mode not in BRIDGE_TOOLS:
        return {"ok": False, "message": f"Invalid bridge mode '{mode}'. Choose: {', '.join(BRIDGE_TOOLS)}",
                "config": runtime.config}
    res = apply_patch(runtime, {"bridgeTools": mode})
    res["message"] = f"bridgeTools={mode}. Restart the session or wait for the next turn to resync the catalog."
    return res


def handle_mode(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    if not args:
        return {"ok": True, "message": f"mode={runtime.config.mode}", "config": runtime.config}
    mode = args[0].lower()
    if mode == "plan":
        return {"ok": False, "message": "mode=plan is refused: agy does not enforce review-only writes. Use readonly if you need a read-only guard.",
                "config": runtime.config}
    if mode != "accept-edits":
        return {"ok": False, "message": "Usage: /agy mode <accept-edits>", "config": runtime.config}
    return apply_patch(runtime, {"mode": mode})


def handle_handoff(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    if not args:
        return {"ok": True, "message": f"handoff={runtime.config.handoff}", "config": runtime.config}
    mode = args[0].lower()
    if mode not in HANDOFF_MODES:
        return {"ok": False, "message": f"Usage: /agy handoff <{'|'.join(HANDOFF_MODES)}>", "config": runtime.config}
    return apply_patch(runtime, {"handoff": mode})


def handle_engine(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    if not args:
        return {"ok": True, "message": f"engine={runtime.config.engine}", "config": runtime.config}
    engine = args[0].lower()
    if engine not in ENGINES:
        return {"ok": False, "message": f"Usage: /agy engine <{'|'.join(ENGINES)}>", "config": runtime.config}
    res = apply_patch(runtime, {"engine": engine})
    res["message"] = f"engine={engine}. Restart pi (or start a new session) for the engine change to take effect."
    return res


def handle_model(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    if not args:
        return {"ok": True, "message": f"defaultModel={runtime.config.default_model}", "config": runtime.config}
    model = args[0].strip()
    if not model:
        return {"ok": False, "message": "Usage: /agy model <name>", "config": runtime.config}
    return apply_patch(runtime, {"defaultModel": model})


def handle_thinking(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    if not args:
        return {"ok": True, "message": f"defaultThinking={runtime.config.default_thinking}", "config": runtime.config}
    level = args[0].lower()
    if level not in THINKING_TIERS:
        return {"ok": False, "message": f"Usage: /agy thinking <{'|'.join(THINKING_TIERS)}>", "config": runtime.config}
    return apply_patch(runtime, {"defaultThinking": level})


def handle_timeout(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    if not args:
        return {"ok": True, "message": f"turnTimeoutMin={runtime.config.turn_timeout_min}", "config": runtime.config}
    try:
        value = int(args[0])
    except ValueError:
        return {"ok": False, "message": "Usage: /agy timeout <minutes> (0 = unlimited, max 1440)", "config": runtime.config}
    if value < 0 or value > MAX_TURN_CAP_MIN:
        return {"ok": False, "message": f"timeout must be between 0 and {MAX_TURN_CAP_MIN} minutes", "config": runtime.config}
    return apply_patch(runtime, {"turnTimeoutMin": value})


def handle_status(runtime: Any, args: list[str], ctx: Any = None) -> dict[str, Any]:
    text = format_status(runtime.config)
    if callable(getattr(runtime, "status_extra", None)):
        extra = runtime.status_extra()
        if extra:
            text += "\n" + str(extra)
    return {"ok": True, "message": text, "config": runtime.config}
