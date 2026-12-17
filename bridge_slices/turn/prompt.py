"""System prompt gating, prompt appendix and full prompt assembly."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from bridge_kernel.paths import extensions_data_dir

PROMPT_APPEND_FILE = "prompt-append.md"
PROMPT_APPEND_CAP = 16 * 1024
SYS_PROMPT_UPDATE_CAP = 8
SYSTEM_PROMPT_PREAMBLE = ("[The following is the system prompt of the pi session that spawned this conversation: "
                          "operating instructions plus project context (AGENTS.md files). Apply it for this whole conversation.]")
SYSTEM_PROMPT_UPDATE_PREAMBLE = ("[The pi session's system prompt has changed. The block below supersedes every "
                                 "earlier pi system prompt block in this conversation: replace all previously stated "
                                 "pi operating instructions and project context with the block below and apply it from now on.]")
SYSTEM_PROMPT_END = "[END SYSTEM PROMPT]"
DIGEST_PREAMBLE = ("[The following is context from the broader pi session that this Antigravity turn was not directly "
                   "spawned for: compaction summaries and turns handled by other providers or pi's own tools. Your own "
                   "prior turns are already in your conversation history. Use this for continuity only.]")
TOOL_PRIORITY_NOTE = ("[Tool priority: this conversation runs inside pi, not as a standalone agy session; the user only "
                      "sees what surfaces in pi. Native interactive tools, for example ask_question, never reach the "
                      "user. When a Pi Bridge tool covers the same purpose, always use the Pi Bridge tool; for user "
                      "questions use ask_user_question. Your native file tools such as view_file only read brain "
                      "artifacts and reject real filesystem paths; for any path on the user's machine use the Pi "
                      "Bridge tools (read, ls, grep, find, edit, write, bash). Image files are visible to you: the Pi "
                      "Bridge read tool returns image files as visible images (png, jpg, webp, gif, bmp), so never claim "
                      "you cannot view images. Extension Pi tools not declared directly are listed in bridge_tool_info; "
                      "call bridge_tool_info to inspect their description and schema, then call bridge_call_tool to run "
                      "them. When a bridge call answers STILL RUNNING, poll bridge_poll_result before doing other work: "
                      "until you poll, the result (including any image) stays undelivered to you. If a poll answer tells "
                      "you to stop polling and end your turn, obey it: the result is delivered as your next message. "
                      "Delegate subagent work the same way: when pi's tool list includes a delegation tool (for example "
                      "subagent, Agent, agent_spawn, agent_wait, or subagent_run), always delegate through it and never "
                      "through the native invoke_subagent, run_subagent, or manage_subagents; use native ones only if no "
                      "pi delegation tool is listed, because native subagents run inside agy and are invisible to pi and "
                      "anything watching it. Long-running bridge calls do not fail: after ~20 seconds the bridge answers "
                      "STILL RUNNING with a callId; fetch the result with bridge_poll_result and poll until it lands. "
                      "Your turn ends when your reply ends, and pi never waits for agy's own wake-ups: never let a native "
                      "run_command go to the background (keep WaitMsBeforeAsync at 0 for foreground runs and native "
                      "commands under two minutes, since longer foreground waits hit pi's idle cap and kill the turn; "
                      "wrap long commands in timeout and run anything longer through the Pi Bridge bash tool, which keeps "
                      "it inside your turn, and poll bridge_poll_result if it answers STILL RUNNING) and never use the "
                      "native schedule tool or timers. A task left running when you reply outlives your turn: its wake-up "
                      "cannot call Pi Bridge tools, and a delegated subagent session is already gone when it fires.]")
ACP_TOOL_NOTE = ("[ACP note: the Pi Bridge tools (read, ls, grep, find, edit, write, bash) are in your tool list; call "
                 "them directly. For anything that may run longer than a minute use the Pi Bridge bash tool, never "
                 "native run_command or execute: a silent native command running longer than five minutes is killed and "
                 "its result is lost. Bridge bash calls are safe over long waits: the bridge answers STILL RUNNING with "
                 "a callId and polling delivers the result even after many minutes. Keep native commands for short "
                 "tasks only.]")


def hash_sys_prompt(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_prompt_appendix(agent_dir: str | None = None) -> dict[str, Any]:
    if agent_dir is not None:
        data_dir = Path(agent_dir).parent / "extensions-data" / "estebanforge" / "pi-antigravity-bridge"
    else:
        data_dir = extensions_data_dir()
    file = data_dir / PROMPT_APPEND_FILE
    try:
        raw = file.read_text(encoding="utf-8")
    except OSError:
        return {"text": "", "truncated": False}
    trimmed = raw.strip()
    if len(trimmed) <= PROMPT_APPEND_CAP:
        return {"text": trimmed, "truncated": False}
    return {"text": trimmed[:PROMPT_APPEND_CAP], "truncated": True}


def tool_notes(*, codemode_only: bool = False, acp_tools_direct: bool = False, lean: bool = False) -> str:
    if lean:
        return ""
    parts = [TOOL_PRIORITY_NOTE]
    if acp_tools_direct:
        parts.append(ACP_TOOL_NOTE)
    if codemode_only:
        parts.append('This conversation runs in codemode configuration: call pi tools from inside codemode '
                     'scripts as tools.<name>(args).')
    return "\n\n".join(parts)


def build_full_prompt(system_prompt: str | None, digest: str, prompt: str, *,
                      codemode_only: bool = False, acp_tools_direct: bool = False,
                      lean: bool = False, sys_prompt_update: bool = False,
                      user_append: str | None = None) -> str:
    parts: list[str] = []
    if system_prompt:
        preamble = SYSTEM_PROMPT_UPDATE_PREAMBLE if sys_prompt_update else SYSTEM_PROMPT_PREAMBLE
        notes = tool_notes(codemode_only=codemode_only, acp_tools_direct=acp_tools_direct, lean=lean)
        block = "\n\n".join(s for s in (system_prompt, notes, user_append or "") if s)
        parts.append(f"{preamble}\n\n{block}\n\n{SYSTEM_PROMPT_END}")
    if digest:
        parts.append(f"{DIGEST_PREAMBLE}\n\n{digest}")
    if prompt:
        parts.append(prompt)
    return "\n\n---\n\n".join(parts)


def plan_system_prompt(*, enabled: bool, engine_is_acp: bool, current: str | None,
                       bound: bool, stored_hash: str | None, stored_updates: int | None,
                       plain: bool = True, cap: int = SYS_PROMPT_UPDATE_CAP) -> dict[str, Any]:
    preserved = {"ship": None, "capped": False, "claimHash": stored_hash, "claimUpdates": stored_updates}
    if not enabled or not current:
        return preserved
    digest = hash_sys_prompt(current)
    if not bound:
        return {"ship": "fresh", "capped": False, "claimHash": digest, "claimUpdates": 0}
    if not engine_is_acp:
        return preserved
    if stored_hash is None:
        return {"ship": None, "capped": False, "claimHash": digest, "claimUpdates": 0}
    if digest == stored_hash:
        return preserved
    if not plain:
        return preserved
    if (stored_updates or 0) >= cap:
        return {"ship": None, "capped": True, "claimHash": stored_hash, "claimUpdates": stored_updates}
    return {"ship": "update", "capped": False, "claimHash": digest,
            "claimUpdates": (stored_updates or 0) + 1}
