"""One-shot gated web delegate tools: agy_web_search and agy_read_url."""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import signal
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from bridge_kernel.process import kill_process_tree, spawn_detached
from bridge_kernel.redact import redact_text

WEB_AGENT_PREFIX = "pi-bridge-web-"
DEADLINE_MS = 120_000
MAX_OUTPUT_BYTES = 2 * 1024 * 1024
MAX_QUERY_CHARS = 2000
ALLOWED_TOOLS = {"search_web", "read_url_content"}
ORPHAN_GRACE_MS = 24 * 60 * 60 * 1000
QUOTA_NOTE = "Each call spawns a one-shot Antigravity CLI process and consumes your Antigravity quota."


def web_agents_root() -> Path:
    override = os.environ.get("AGY_AGENTS_ROOT")
    if override:
        return Path(override)
    home = os.environ.get("AGY_GEMINI_HOME")
    return (Path(home) if home else Path.home() / ".gemini") / "config" / "agents"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def web_agent_md(name: str) -> str:
    return (f"---\nname: {name}\ndescription: Temporary Pi web delegate\nmainAgent: true\nsubagent: false\n"
            "model: inherit\nexcludeDefaultComponents: true\ninheritCustomizations: false\ninheritMcp: false\n"
            "commandExecutionPolicy: auto\ntools:\n  - search_web\n  - read_url_content\nskills: []\nrules: []\n"
            "agents: []\nmcpServers: []\n---\n\nAnswer the user's query using search_web (and read_url_content when a page "
            "must be opened). Cite sources. Use no other tools.\n")


def sweep_stale_web_agents(root: str | Path | None = None, now_ms: int | None = None,
                           prefix: str = WEB_AGENT_PREFIX) -> int:
    r = Path(root) if root is not None else web_agents_root()
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    removed = 0
    try:
        entries = list(r.iterdir())
    except OSError:
        return 0
    for entry in entries:
        if not entry.name.startswith(prefix):
            continue
        if _is_stale(entry, now):
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
    return removed


def _is_stale(entry: Path, now_ms: int) -> bool:
    try:
        raw = (entry / ".pid").read_text().strip()
    except Exception:
        raw = ""
    try:
        pid = int(raw)
    except ValueError:
        pid = 0
    if pid > 0:
        return not _pid_alive(pid)
    try:
        return now_ms - entry.stat().st_mtime * 1000 > ORPHAN_GRACE_MS
    except OSError:
        return True


def web_run_result(ok: bool, **kw: Any) -> dict[str, Any]:
    return {"ok": True, "response": kw.get("response", "")} if ok else {"ok": False, "error": kw.get("error", "")}


def run_web_agent(*, prompt: str, gated_tool: str, bin: str = "agy", agents_root: str | Path | None = None,
                  cwd: str | None = None, timeout_ms: int = DEADLINE_MS, signal_obj: Any = None,
                  max_output_bytes: int = MAX_OUTPUT_BYTES) -> dict[str, Any]:
    root = Path(agents_root) if agents_root is not None else web_agents_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
        name = f"{WEB_AGENT_PREFIX}{os.getpid()}-{int(time.time()):x}-{secrets.token_hex(4)}"
        d = root / name
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        (d / "agent.md").write_text(web_agent_md(name))
        (d / ".pid").write_text(f"{os.getpid()}\n")
        for p in (d / "agent.md", d / ".pid"):
            try: os.chmod(p, 0o600)
            except OSError: pass
    except Exception as exc:
        return web_run_result(False, error=f"failed to stage web agent: {exc}")
    args = [bin, "--agent", name, "--print", prompt, "--mode", "plan",
            "--output-format", "stream-json", "--disable-slash-commands"]
    proc = None
    failed = ""
    allowed_used = False
    response = ""
    stderr_tail = ""
    bytes_seen = 0
    try:
        proc = spawn_detached(args, cwd=cwd or os.getcwd())
        try: proc.stdin.close()
        except Exception: pass
        deadline = time.time() + timeout_ms / 1000.0
        timer_fired = threading.Event()
        stopped = threading.Event()
        def stop() -> None:
            if stopped.is_set(): return
            stopped.set()
            if proc and proc.poll() is None:
                kill_process_tree(proc, signal.SIGTERM)
        timer = threading.Timer(max(0.001, timeout_ms / 1000.0), lambda: (timer_fired.set(), stop()))
        timer.daemon = True; timer.start()
        def abort_watch() -> None:
            while not stopped.is_set() and proc.poll() is None:
                if signal_obj is not None and _aborted(signal_obj):
                    stop(); return
                if time.time() > deadline:
                    timer_fired.set(); stop(); return
                stopped.wait(0.05)
        threading.Thread(target=abort_watch, daemon=True).start()
        def handle_line(line: str) -> None:
            nonlocal failed, allowed_used, response
            text = line.strip()
            if not text.startswith("{") or failed:
                return
            try:
                frame = json.loads(text)
            except ValueError:
                return
            if not isinstance(frame, dict):
                return
            if frame.get("event") == "step_update" and isinstance(frame.get("step_update"), dict):
                step = frame["step_update"]
                if step.get("step_type") != "tool" or not isinstance(step.get("tool_name"), str):
                    return
                tool_name = step["tool_name"]
                state = step.get("state")
                if tool_name in ALLOWED_TOOLS:
                    if state in ("DONE", "OK"):
                        allowed_used = True
                elif state in ("ACTIVE", "DONE"):
                    failed = f"Antigravity web agent used a disallowed tool: {tool_name}"
                    stop()
            elif frame.get("event") == "result" and isinstance(frame.get("result"), dict):
                result = frame["result"]
                if result.get("status") not in ("SUCCESS", "OK"):
                    failed = f"Antigravity web run reported status {result.get('status')}"
                    stop(); return
                if isinstance(result.get("response"), str):
                    response = result["response"]
        try:
            for raw in iter(proc.stdout.readline, ""):
                if stopped.is_set():
                    break
                bytes_seen += len(raw.encode("utf-8", errors="replace"))
                if bytes_seen > max_output_bytes:
                    failed = "Antigravity web run output exceeded the 2 MiB limit"; stop(); break
                handle_line(raw)
                if failed:
                    break
        except Exception as exc:
            if not failed:
                failed = redact_text(str(exc))
        timer.cancel(); stopped.set()
        try:
            if proc and proc.poll() is None:
                try: proc.wait(timeout=1)
                except Exception: stop()
        except Exception:
            pass
        if proc and proc.stderr is not None:
            try:
                stderr_tail = redact_text(proc.stderr.read()[-1000:])
            except Exception:
                pass
    except Exception as exc:
        failed = failed or f"spawn failed: {redact_text(str(exc))}"
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if failed:
        return web_run_result(False, error=failed)
    if not allowed_used:
        detail = f" ({stderr_tail.strip()})" if stderr_tail.strip() else ""
        return web_run_result(False, error=f"web agent produced no observed {gated_tool} step{detail}")
    if not response:
        return web_run_result(False, error="web agent returned an empty response")
    return web_run_result(True, response=response)


def _aborted(signal_obj: Any) -> bool:
    try:
        if hasattr(signal_obj, "is_set"): return bool(signal_obj.is_set())
        if callable(signal_obj): return bool(signal_obj())
        return bool(getattr(signal_obj, "aborted", False))
    except Exception:
        return False


def validate_web_query(params: Any) -> tuple[str | None, str | None]:
    query = params.get("query").strip() if isinstance(params, dict) and isinstance(params.get("query"), str) else ""
    if not query:
        return None, "query must be a non-empty string"
    if len(query) > MAX_QUERY_CHARS:
        return None, f"query exceeds {MAX_QUERY_CHARS} characters"
    return query, None


def validate_url(params: Any) -> tuple[str | None, str | None]:
    raw = params.get("url").strip() if isinstance(params, dict) and isinstance(params.get("url"), str) else ""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return None, "url must be an absolute http(s) URL"
    if not parsed.scheme or not parsed.netloc or parsed.scheme not in ("http", "https"):
        return None, "only http and https URLs are supported" if parsed.scheme else "url must be an absolute http(s) URL"
    return raw, None


def web_tool_schemas() -> list[dict[str, Any]]:
    return [
        {"name": "agy_web_search", "label": "Antigravity Web Search",
         "description": f"Search the live web via Google Antigravity. Returns a short cited answer, not raw results. {QUOTA_NOTE}",
         "parameters": {"type": "object", "properties": {"query": {"type": "string", "maxLength": MAX_QUERY_CHARS}}, "required": ["query"]}},
        {"name": "agy_read_url", "label": "Antigravity Read URL",
         "description": f"Fetch the content of a public http(s) URL via Google Antigravity. {QUOTA_NOTE}",
         "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
    ]


def register_web_tools(api: Any, config: Any, *, bin: str = "agy", cwd: str | None = None,
                       timeout_ms: int = DEADLINE_MS, agents_root: str | Path | None = None) -> list[dict[str, Any]]:
    """Register web tools only when config.webTools is enabled."""
    if not getattr(config, "web_tools", False):
        return []
    sweep_stale_web_agents(agents_root)
    schemas = {s["name"]: s for s in web_tool_schemas()}
    registered: list[dict[str, Any]] = []

    def make_search():
        def execute(params: dict[str, Any], signal_obj: Any = None, **kw: Any) -> dict[str, Any]:
            query, err = validate_web_query(params)
            if err: return {"content": [{"type": "text", "text": err}], "isError": True, "details": {}}
            run = run_web_agent(prompt=query, gated_tool="search_web", bin=bin, agents_root=agents_root,
                                cwd=cwd, timeout_ms=timeout_ms, signal_obj=signal_obj)
            if not run["ok"]:
                return {"content": [{"type": "text", "text": f"Web search failed: {run['error']}"}], "isError": True, "details": {}}
            return {"content": [{"type": "text", "text": run["response"]}], "details": {}}
        return execute

    def make_read_url():
        def execute(params: dict[str, Any], signal_obj: Any = None, **kw: Any) -> dict[str, Any]:
            url, err = validate_url(params)
            if err: return {"content": [{"type": "text", "text": err}], "isError": True, "details": {}}
            prompt = (f"Read the content of {url} with read_url_content and return its main content as plain text. "
                      "Keep the structure (headings, lists) but drop navigation and ads.")
            run = run_web_agent(prompt=prompt, gated_tool="read_url_content", bin=bin, agents_root=agents_root,
                                cwd=cwd, timeout_ms=timeout_ms, signal_obj=signal_obj)
            if not run["ok"]:
                return {"content": [{"type": "text", "text": f"URL read failed: {run['error']}"}], "isError": True, "details": {}}
            return {"content": [{"type": "text", "text": run["response"]}], "details": {}}
        return execute

    for name, factory in (("agy_web_search", make_search), ("agy_read_url", make_read_url)):
        schema = schemas[name]; execute = factory()
        registered.append({"schema": schema, "execute": execute})
        register = getattr(api, "register_tool", None) if api is not None else None
        if callable(register):
            try: register(schema, execute)
            except Exception: pass
    return registered
