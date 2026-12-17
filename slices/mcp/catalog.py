"""Dynamic bridge tool catalog filtering, partitioning and info/call schemas."""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

TOOL_INFO_TOOL_NAME = "bridge_tool_info"
CALL_TOOL_NAME = "bridge_call_tool"
POLL_TOOL_NAME = "bridge_poll_result"
ACTIVATE_SKILL_TOOL_NAME = "activate_skill"
MAX_DESC_NAMES_CHARS = 4000
MAX_INFO_TOOLS_PER_CALL = 20
PI_DEFAULT_TOOLS = {"read", "bash", "edit", "write", "grep", "find", "ls"}
PI_BUILTIN_MCP_PATHS = {"builtin:mcp", "builtin:tool-search"}
BRIDGE_INTERNAL_TOOLS = {"AskAntigravity", "antigravity", "agy_web_search", "agy_read_url",
                         POLL_TOOL_NAME, ACTIVATE_SKILL_TOOL_NAME, TOOL_INFO_TOOL_NAME, CALL_TOOL_NAME}
DEFAULT_INPUT_SCHEMA = {"type": "object", "properties": {}, "additionalProperties": True}


def serialize_tool_schema(parameters: Any) -> dict[str, Any]:
    if not isinstance(parameters, dict):
        return dict(DEFAULT_INPUT_SCHEMA)
    try:
        value = json.loads(json.dumps(parameters, ensure_ascii=False))
        return value if isinstance(value, dict) else dict(DEFAULT_INPUT_SCHEMA)
    except (TypeError, ValueError):
        return dict(DEFAULT_INPUT_SCHEMA)


def _source_info(tool: dict[str, Any]) -> dict[str, Any]:
    info = tool.get("sourceInfo")
    return info if isinstance(info, dict) else {}


def _is_builtin_mcp(tool: dict[str, Any]) -> bool:
    info = _source_info(tool)
    return info.get("source") == "builtin" and info.get("path") in PI_BUILTIN_MCP_PATHS


def _is_core_builtin(tool: dict[str, Any]) -> bool:
    return _source_info(tool).get("source") == "builtin" and not _is_builtin_mcp(tool)


def bridged_pi_tools(all_tools: Iterable[dict[str, Any]], active: Iterable[str] | None, mode: str,
                     hidden: set[str] | None, engine: str) -> list[dict[str, Any]]:
    if mode == "none":
        return []
    enabled = set(active or [])
    hidden = hidden or set()
    result: list[dict[str, Any]] = []
    for tool in all_tools:
        name = tool.get("name") if isinstance(tool, dict) else None
        if not isinstance(name, str) or name not in enabled or name in hidden or name in BRIDGE_INTERNAL_TOOLS:
            continue
        if mode == "codemode":
            ok = name == "codemode" or not _is_core_builtin(tool)
        elif mode == "mcp":
            ok = bool(re.search(r"pi-mcp-adapter", str(_source_info(tool).get("source", "")))) or _is_builtin_mcp(tool)
        else:
            ok = (not _is_core_builtin(tool) or (engine == "acp" and name in PI_DEFAULT_TOOLS)
                  or name == "codemode")
        if ok:
            result.append(tool)
    return result


def partition_bridge_tools(tools: Iterable[dict[str, Any]], extra_direct: set[str] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    direct: list[dict[str, Any]] = []
    proxied: list[dict[str, Any]] = []
    extra_direct = extra_direct or set()
    for tool in tools:
        name = tool.get("name")
        if name == "codemode":
            proxied.append(tool)
        elif name in PI_DEFAULT_TOOLS or name in extra_direct:
            direct.append(tool)
        else:
            proxied.append(tool)
    return direct, proxied


def codemode_catalog(authorized: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    authorized = list(authorized)
    cm = next((t for t in authorized if t.get("name") == "codemode"), None)
    proxied = [t for t in authorized if t.get("name") != "codemode"]
    direct = []
    if cm:
        direct.append({"name": cm["name"], "description": cm.get("description") or cm["name"],
                       "inputSchema": serialize_tool_schema(cm.get("parameters"))})
    return direct, proxied


def bridge_catalog_split(authorized: Iterable[dict[str, Any]], *, mode: str, lean: bool,
                         extras: set[str] | None = None) -> dict[str, Any]:
    authorized = list(authorized)
    if mode == "codemode":
        direct, proxied = codemode_catalog(authorized)
        return {"directDefs": direct, "proxiedForInfo": list(authorized) if lean else proxied}
    direct, proxied = partition_bridge_tools(authorized, None if lean else extras)
    return {
        "directDefs": [{"name": t["name"], "description": t.get("description") or t["name"],
                        "inputSchema": serialize_tool_schema(t.get("parameters"))} for t in direct],
        "proxiedForInfo": list(authorized) if lean else proxied,
    }


def bridge_tool_info_def(proxied: Iterable[dict[str, Any]]) -> dict[str, Any]:
    cleaned = [re.sub(r"[\r\n]+", " ", str(t.get("name", ""))).strip() for t in proxied]
    cleaned = [n for n in cleaned if n]
    names_text = ""
    shown = 0
    for name in cleaned:
        nxt = name if shown == 0 else f"{names_text}, {name}"
        if len(nxt) > MAX_DESC_NAMES_CHARS and shown > 0:
            break
        names_text = nxt
        shown += 1
    remainder = len(cleaned) - shown
    suffix = f', ... (+{remainder} more; pass names: ["*"] to list all)' if remainder > 0 else ""
    return {
        "name": TOOL_INFO_TOOL_NAME,
        "description": (f"Inspect description and parameter schema for extension Pi tools before calling them via "
                        f"{CALL_TOOL_NAME}. Pass [\"*\"] to list all names. Available extension tools "
                        f"({len(cleaned)}): {names_text}{suffix}"),
        "inputSchema": {"type": "object", "properties": {"names": {
            "type": "array", "items": {"type": "string"},
            "description": 'Exact Pi tool names to inspect (or ["*"] to list all available extension tools).'}},
            "required": ["names"]},
    }


def bridge_call_tool_def() -> dict[str, Any]:
    return {
        "name": CALL_TOOL_NAME,
        "description": (f"Invoke an extension Pi tool listed in {TOOL_INFO_TOOL_NAME}. Inspect its schema with "
                        f"{TOOL_INFO_TOOL_NAME} first, then pass its exact name and a stringified JSON object in "
                        "arguments_json."),
        "inputSchema": {"type": "object", "properties": {
            "name": {"type": "string", "description": "Exact Pi tool name to invoke."},
            "arguments_json": {"type": "string", "description": "Stringified JSON object of tool arguments (omit or '{}' if none)."}},
            "required": ["name"]},
    }


def format_bridge_tool_info(authorized: Iterable[dict[str, Any]], raw_names: Any) -> dict[str, Any]:
    authorized = list(authorized)
    names: list[str] = []
    if isinstance(raw_names, list):
        names = [n.strip() for n in raw_names if isinstance(n, str) and n.strip()]
    if not names:
        return {"content": [{"type": "text", "text": "Error: names must be a non-empty array of tool names"}],
                "isError": True}
    if "*" in names:
        listing = ", ".join(str(t.get("name")) for t in authorized) or "(none)"
        return {"content": [{"type": "text", "text": f"Available extension tools ({len(authorized)}): {listing}"}],
                "isError": False}
    capped = names[:MAX_INFO_TOOLS_PER_CALL]
    by_name = {t.get("name"): t for t in authorized}
    sections: list[str] = []
    missing: list[str] = []
    for name in capped:
        tool = by_name.get(name)
        if not tool:
            missing.append(name)
            continue
        schema = json.dumps(serialize_tool_schema(tool.get("parameters")), ensure_ascii=False, indent=2)
        sections.append(f"### {tool.get('name')}\n{tool.get('description') or tool.get('name')}\n\n"
                        f"Parameters schema:\n{schema}")
    if missing:
        sections.append(f"Unknown or inactive tools: {', '.join(missing)}")
    if len(names) > MAX_INFO_TOOLS_PER_CALL:
        sections.append(f"Note: truncated to first {MAX_INFO_TOOLS_PER_CALL} requested tools ({len(names)} requested).")
    return {"content": [{"type": "text", "text": "\n\n---\n\n".join(sections)}],
            "isError": len(missing) == len(capped)}


def parse_bridge_call_request(raw: dict[str, Any], authorized: Iterable[dict[str, Any]]) -> dict[str, Any]:
    authorized = list(authorized)
    name = raw.get("name").strip() if isinstance(raw.get("name"), str) else ""
    if not name:
        return {"ok": False, "error": "Error: name must be a non-empty string"}
    if name in BRIDGE_INTERNAL_TOOLS or not any(t.get("name") == name for t in authorized):
        return {"ok": False, "error": f"Pi tool {name} is not active or not exposed to Antigravity"}
    raw_json = raw.get("arguments_json")
    if raw_json is None or raw_json == "":
        return {"ok": True, "name": name, "args": {}}
    if isinstance(raw_json, dict):
        return {"ok": True, "name": name, "args": raw_json}
    if not isinstance(raw_json, str):
        return {"ok": False, "error": "Error: arguments_json must be a stringified JSON object"}
    try:
        parsed = json.loads(raw_json)
    except ValueError as exc:
        return {"ok": False, "error": f"Error: invalid arguments_json ({exc})"}
    if not isinstance(parsed, dict):
        return {"ok": False, "error": "Error: arguments_json must decode to a JSON object"}
    return {"ok": True, "name": name, "args": parsed}
