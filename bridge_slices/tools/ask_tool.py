"""AskAntigravity tool schema and registration."""
from __future__ import annotations

from typing import Any

from bridge_slices.tools.ask_runner import (ASK_AGENT_TOOLS, BackgroundAskRegistry, DEFAULT_TIMEOUT_MIN,
                                     MAX_TIMEOUT_MINUTES, execute_ask_antigravity, reviewer_agent_md)

ASK_TOOL_NAMES = ("AskAntigravity", "gemini", "antigravity", "agy")

ASK_DESCRIPTION = (
    "Delegate a self-contained sub-task to Google Antigravity (`agy` CLI). "
    "Reached under three equivalent names: gemini, antigravity, agy. "
    "One-shot isolated runs by default; pass conversationId to continue. "
    "mode=plan stages a restricted read-only reviewer damper (not a security boundary); "
    "mode=accept-edits applies edits. thinking/effort are synonyms, values minimal|low|medium|high|xhigh|max."
)


def ask_tool_schema() -> dict[str, Any]:
    return {
        "name": "AskAntigravity",
        "aliases": ["gemini", "antigravity", "agy"],
        "description": ASK_DESCRIPTION,
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Complete self-contained task description."},
                "model": {"type": "string", "description": "Model id or alias; defaults to configured model."},
                "mode": {"type": "string", "enum": ["plan", "accept-edits"]},
                "conversationId": {"type": "string", "description": "Resume a previous conversation id."},
                "thinking": {"type": "string", "enum": ["minimal", "low", "medium", "high", "xhigh", "max"]},
                "effort": {"type": "string", "enum": ["minimal", "low", "medium", "high", "xhigh", "max"]},
                "digest": {"type": "boolean"},
                "timeoutMinutes": {"type": "number", "minimum": 0.001, "maximum": MAX_TIMEOUT_MINUTES, "default": DEFAULT_TIMEOUT_MIN},
                "background": {"type": "boolean"},
                "cwd": {"type": "string"},
                "includeContext": {"type": "boolean"},
                "action": {"type": "string", "enum": ["run", "stop", "list"]},
                "runId": {"type": "string"},
            },
            "required": ["prompt"],
        },
    }


def validate_ask_params(params: Any) -> str | None:
    if not isinstance(params, dict):
        return "params must be an object"
    prompt = params.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return "prompt is required and must be non-empty."
    if "model" in params and isinstance(params["model"], str) and params["model"].strip().startswith("-"):
        return f'model value "{params["model"]}" starts with "-" - not a valid model id.'
    t, e = params.get("thinking"), params.get("effort")
    if isinstance(t, str) and isinstance(e, str) and t != e:
        return "thinking and effort are synonyms for the same knob - pass one, not both with different values."
    tm = params.get("timeoutMinutes")
    if tm is not None and (isinstance(tm, bool) or not isinstance(tm, (int, float)) or not (0 < tm <= MAX_TIMEOUT_MINUTES)):
        return f"timeoutMinutes must be a positive number of minutes up to {MAX_TIMEOUT_MINUTES}."
    return None


def register_ask_tool(api: Any, runtime: Any, *, binary_provider: Any = None,
                      registry: BackgroundAskRegistry | None = None) -> dict[str, Any]:
    registry = registry or BackgroundAskRegistry()
    schema = ask_tool_schema()

    def execute(params: dict[str, Any], ctx: Any = None, **kw: Any) -> dict[str, Any]:
        action = params.get("action", "run")
        if action == "list":
            return {"content": [{"type": "text", "text": str(registry.list())}], "runs": registry.list()}
        if action == "stop":
            stopped = registry.stop(params.get("runId"))
            return {"content": [{"type": "text", "text": f"stopped: {', '.join(stopped) or 'none'}"}], "stopped": stopped}
        error = validate_ask_params(params)
        if error:
            return {"content": [{"type": "text", "text": error}], "error": error}
        cfg = runtime.config
        cwd = params.get("cwd") or getattr(ctx, "cwd", None) or "."
        binary = binary_provider() if callable(binary_provider) else getattr(runtime, "agy_bin", None) or "agy"
        catalog = getattr(runtime, "catalog", None) or getattr(runtime, "model_catalog", None)
        return execute_ask_antigravity(params, config=cfg, cwd=cwd, catalog=catalog, binary=binary,
                                       background_registry=registry, signal_obj=getattr(ctx, "signal", None))

    def tool_call(tool_call_id: str, params: dict[str, Any], ctx: Any = None, **kw: Any) -> dict[str, Any]:
        return execute(params, ctx, **kw)

    reg: dict[str, Any] = {"name": schema["name"], "aliases": schema["aliases"], "schema": schema,
                           "execute": execute, "tool_call": tool_call, "registry": registry}
    if api is not None:
        register = getattr(api, "register_tool", None) or getattr(api, "tool", None)
        if callable(register):
            try:
                register(schema, execute)
            except TypeError:
                try:
                    register(schema["name"], schema, execute)
                except Exception:
                    pass
            except Exception:
                pass
    return reg
