"""Lean ACP agent staging (config.acp.leanAgentOptIn)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

LEAN_AGENT_NAME = "pi-bridge-lean"
DIRECT_TOOL_NAMES = ["read", "bash", "edit", "write", "grep", "find", "ls"]
COMPACT_RETURN_SENTENCE = "Batch related steps into one script; compute and filter inside the script and return only what the answer needs."


def lean_agent_body(tools: list[dict[str, Any]], *, codemode_direct: bool = False) -> str:
    available = {str(t.get("name")) for t in tools if isinstance(t, dict) and t.get("name")}
    direct = [n for n in DIRECT_TOOL_NAMES if n in available]
    parts = [
        'You run embedded in pi as a lean agent: your only tool is call_mcp_tool, and it reaches exactly one MCP server, "pi-bridge" (the pi extension bridge).',
        'Call it with ServerName "pi-bridge", ToolName set to the pi tool name, and Arguments set to that tool\'s arguments object.',
    ]
    if direct:
        parts.append(f"Direct pi tools, call by ToolName with their arguments: {', '.join(direct)}.")
    if "codemode" in available:
        if codemode_direct:
            parts.append('All pi tool work runs through ToolName "codemode": Arguments {"code": "<JavaScript source>"}.')
        else:
            parts.append('Batched or multi-step work can also run through ToolName "bridge_call_tool" with Arguments {"name":"codemode","arguments_json":"{\\"code\\":\\"<JavaScript source>\\"}"}.')
        cm = next((t for t in tools if isinstance(t, dict) and t.get("name") == "codemode"), {})
        desc = cm.get("description") if isinstance(cm, dict) else None
        parts.append(desc if desc else 'Scripts run pi-side as the body of an async function: top-level await and return work; call pi tools as tools.<name>(args). ALL_TOOLS lists every callable tool, searchTools("<query>") ranks them, and describeTool("<name>") shows a call shape before you use it.')
        parts.append(COMPACT_RETURN_SENTENCE)
    parts.append('Other pi tools (extensions) are not advertised by name: call ToolName "bridge_tool_info" with Arguments {"names":["*"]} to list them, or {"names":["<tool>"]} for one tool\'s schema, then run one with ToolName "bridge_call_tool" and Arguments {"name":"<tool>","arguments_json":"<its arguments as a stringified JSON object>"}.')
    parts.append('When a call answers STILL RUNNING with a callId, call ToolName "bridge_poll_result" with Arguments {"callId":"<id>"} until it settles. If the poll answer tells you to stop polling and end the turn, obey it: the settled result arrives as your next message.')
    parts.append("Your native task and subagent tools are not pi's: never delegate through native subagent tools, do the work yourself through the pi tools above, and keep results in your reply. The pi read tool returns image files as visible images. When you need the user's input, ask through pi's ask_user_question tool (discover it with bridge_tool_info).")
    return "\n\n".join(parts) + "\n"


def lean_agent_md(name: str, body: str) -> str:
    return "\n".join([
        "---", f"name: {name}", 'description: "pi-bridge lean agent (pi tools only)"', "mainAgent: true",
        "model: inherit", "subagent: false", "agents: []", "excludeDefaultComponents: true",
        "inheritCustomizations: false", "mcpServers:", "  - name: pi-bridge", "---", "", body,
    ])


def stage_lean_agent_in_home(*, staged_home: str | Path, name: str, body: str,
                             gemini_home: str | Path | None = None) -> None:
    home = Path(staged_home)
    config_dir = home / "config"; staged_agents = config_dir / "agents"
    global_home = Path(gemini_home) if gemini_home is not None else (
        Path(os.environ["AGY_GEMINI_HOME"]) if os.environ.get("AGY_GEMINI_HOME") else Path.home() / ".gemini")
    global_agents = global_home / "config" / "agents"
    config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        if staged_agents.is_symlink():
            staged_agents.unlink()
    except FileNotFoundError:
        pass
    staged_agents.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        user_entries = list(global_agents.iterdir())
    except OSError:
        user_entries = []
    for entry in user_entries:
        if entry.name == name:
            continue
        try:
            if not entry.is_dir() and not entry.is_symlink():
                continue
        except OSError:
            continue
        target = staged_agents / entry.name
        if not target.exists() and not target.is_symlink():
            target.symlink_to(entry, target_is_directory=True)
    lean_dir = staged_agents / name
    lean_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    md = lean_dir / "agent.md"
    md.write_text(lean_agent_md(name, body), encoding="utf-8")
    try: os.chmod(md, 0o600)
    except OSError: pass
