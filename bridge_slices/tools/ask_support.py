"""Shared helpers, prompts and staging for AskAntigravity."""
from __future__ import annotations

import re
import threading
import uuid
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

from bridge_slices.turn.model_resolver import normalize_catalog, resolve_effort, resolve_model

CONV_ID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
ASK_AGENT_PREFIX = "pi-bridge-ask-"
DEFAULT_TIMEOUT_MIN = 30
MAX_TIMEOUT_MINUTES = 120
ASK_AGENT_TOOLS = ["view_file", "run_command"]
REVIEWER_GUARD = "You are a strict read-only code reviewer. Review, analyze, and plan; never modify anything."
PLAN_HEADLESS_GUARD = (
    "PLAN MODE: do not modify files, run write/delete commands, or apply patches. "
    "Return a concrete plan and findings only."
)
DIGEST_GUARD = "Respond with a compact digest (bulleted summary, key files, findings) unless code is explicitly requested."


def ask_agents_root() -> Path:
    import os
    override = os.environ.get("AGY_AGENTS_ROOT")
    if override:
        return Path(override)
    home = os.environ.get("AGY_GEMINI_HOME")
    base = Path(home) if home else Path.home() / ".gemini"
    return base / "config" / "agents"


def reviewer_agent_md(name: str) -> str:
    return "\n".join([
        "---", f"name: {name}", "description: Temporary Pi plan-mode reviewer", "mainAgent: true",
        "subagent: false", "model: inherit", "excludeDefaultComponents: true",
        "inheritCustomizations: false", "inheritMcp: false", "commandExecutionPolicy: auto",
        "tools:", *[f"  - {t}" for t in ASK_AGENT_TOOLS],
        "skills: []", "rules: []", "agents: []", "mcpServers: []", "---", "", REVIEWER_GUARD, "",
    ])


def stage_reviewer_agent(root: str | Path) -> dict[str, str]:
    r = Path(root)
    r.mkdir(parents=True, exist_ok=True)
    name = f"{ASK_AGENT_PREFIX}{__import__('os').getpid()}-{int(time.time()):x}-{secrets.token_hex(4)}"
    d = r / name
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    (d / "agent.md").write_text(reviewer_agent_md(name))
    (d / ".pid").write_text(f"{__import__('os').getpid()}\n")
    for p in (d / "agent.md", d / ".pid"):
        try: __import__('os').chmod(p, 0o600)
        except OSError: pass
    return {"name": name, "dir": str(d)}


def cleanup_reviewer_agent(staged: dict[str, str] | None) -> None:
    if staged:
        shutil.rmtree(staged.get("dir", ""), ignore_errors=True)


def build_final_prompt(prompt: str, mode: str, use_digest: bool, has_reviewer: bool) -> str:
    parts = [prompt]
    if use_digest:
        parts.append(DIGEST_GUARD)
    if mode == "plan":
        parts.append(REVIEWER_GUARD if has_reviewer else PLAN_HEADLESS_GUARD)
        if not has_reviewer:
            parts.append(PLAN_HEADLESS_GUARD)
    return "\n\n".join(parts)


def effective_skip_permissions(mode: str, skip_permissions: bool) -> bool:
    return bool(skip_permissions) and mode != "plan"


def resolve_ask_model(requested: str, thinking: str | None, config: Any, catalog: Any) -> dict[str, Any]:
    items = normalize_catalog(catalog)
    entry = resolve_model(requested, items) if items else None
    model_id = entry["id"] if entry else requested
    effort = resolve_effort(thinking, getattr(config, "default_thinking", "medium"), entry)
    return {"model": model_id, "requestedModel": requested, "effort": effort,
            "thinking": thinking or getattr(config, "default_thinking", None), "raw": entry is None}


def build_agy_args(prompt: str, *, cwd: str, model: str, mode: str, skip_permissions: bool,
                   effort: str | None = None, conversation_id: str | None = None,
                   agent: str | None = None, extra: list[str] | None = None) -> list[str]:
    args = ["-p", prompt, "--add-dir", cwd, "--model", model, "--mode", mode]
    if effort and effort != "off":
        args.extend(["--effort", effort])
    if effective_skip_permissions(mode, skip_permissions):
        args.append("--dangerously-skip-permissions")
    if agent:
        args.extend(["--agent", agent])
    if conversation_id:
        args.extend(["--conversation", conversation_id])
    elif mode == "plan":
        pass
    if extra:
        args.extend(extra)
    return args


def empty_details(requested_model: str = "", resolved_model: str = "") -> dict[str, Any]:
    return {"requestedModel": requested_model, "resolvedModel": resolved_model, "stderr": "",
            "exitCode": None, "aborted": False, "timedOut": False, "empty": False,
            "durationMs": 0, "conversationId": None, "background": False, "refused": False}




class BackgroundAskRegistry:
    def __init__(self) -> None:
        self.runs: dict[str, AgyRun] = {}
        self.order: list[str] = []
        self.lock = threading.Lock()

    def start(self, run: AgyRun) -> str:
        run_id = f"ask-{uuid.uuid4().hex[:10]}"
        with self.lock:
            self.runs[run_id] = run
            self.order.append(run_id)
            orig_complete = run.on_complete
            def wrapped(details, final):
                details["runId"] = run_id
                if orig_complete:
                    try: orig_complete(details, final)
                    except Exception: pass
            run.on_complete = wrapped
            run.start()
        return run_id

    def get(self, run_id: str) -> AgyRun | None:
        return self.runs.get(run_id)

    def list(self) -> list[dict[str, Any]]:
        out = []
        for rid in self.order:
            run = self.runs.get(rid)
            if run is None: continue
            out.append({"runId": rid, "done": run.future.done(), "aborted": run.aborted,
                        "timedOut": run.timed_out, "answer": run.answer if run.future.done() else None})
        return out

    def stop(self, run_id: str | None = None) -> list[str]:
        stopped = []
        with self.lock:
            ids = [run_id] if run_id else list(self.runs)
            for rid in ids:
                run = self.runs.get(rid)
                if run and not run.future.done():
                    run.kill(); stopped.append(rid)
                elif run_id and run:
                    stopped.append(rid)
        return stopped

    stop_all = stop
