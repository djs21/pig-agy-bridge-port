"""Display-only `antigravity` wrapper tool replaying recorded agy output."""
from __future__ import annotations

from typing import Any

from pabp_slices.turn.native_tools import WrapperReplay

WRAPPER_TOOL_NAME = "antigravity"


def wrapper_tool_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "tool": {"type": "string", "description": "agy tool name that produced this step."},
            "key": {"type": "string", "description": "Internal replay key. Do not fabricate."},
        },
        "required": ["tool", "key"],
    }


def register_antigravity_wrapper(ext: Any, runtime: Any) -> dict[str, Any]:
    replay = getattr(runtime, "replay", None)
    if not isinstance(replay, WrapperReplay):
        replay = WrapperReplay()
        runtime.replay = replay
    schema = wrapper_tool_schema()

    def execute(ctx_or_params: Any, params: Any = None) -> dict[str, Any]:
        data = params if isinstance(params, dict) else (ctx_or_params if isinstance(ctx_or_params, dict) else {})
        key = data.get("key") if isinstance(data.get("key"), str) else ""
        output = replay.take(key)
        if output is None:
            output = f"(no recorded output for {key})"
        return {"content": [{"type": "text", "text": output}], "details": {"replay": True}}

    def prepare_loadout(_loadout: Any) -> dict[str, Any]:
        return {"hiddenDeclarations": [WRAPPER_TOOL_NAME]}

    reg = getattr(ext, "register_tool", None)
    if callable(reg):
        try:
            import pig_sdk
            definition = pig_sdk.ToolDefinition(
                name=WRAPPER_TOOL_NAME, label="Antigravity", description="",
                parameters=schema, execute=execute, exposure="model-only",
                prepare_loadout=prepare_loadout)
            reg(definition)
            return {"name": WRAPPER_TOOL_NAME, "schema": schema, "execute": execute}
        except Exception:
            pass
    tool = getattr(ext, "tool", None)
    if callable(tool):
        try:
            tool(WRAPPER_TOOL_NAME, "", schema, execute)
        except Exception:
            pass
    return {"name": WRAPPER_TOOL_NAME, "schema": schema, "execute": execute}
