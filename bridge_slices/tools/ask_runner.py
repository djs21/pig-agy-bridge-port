"""One-shot and background delegation runner for AskAntigravity."""
from __future__ import annotations

import re
import secrets
import shutil
import signal
import threading
import time
import uuid
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Callable

from bridge_kernel.config.load import load_config
from bridge_kernel.process import kill_process_tree, spawn_detached
from bridge_kernel.redact import redact_text
from bridge_slices.engine.stream_json.sanitizer import StreamSanitizer, sanitize_system_message
from bridge_slices.tools.ask_support import (ASK_AGENT_PREFIX, ASK_AGENT_TOOLS, BackgroundAskRegistry, CONV_ID_RE,
    DEFAULT_TIMEOUT_MIN, DIGEST_GUARD, MAX_TIMEOUT_MINUTES, PLAN_HEADLESS_GUARD, REVIEWER_GUARD, ask_agents_root,
    build_agy_args, build_final_prompt, cleanup_reviewer_agent, effective_skip_permissions, empty_details,
    resolve_ask_model, reviewer_agent_md, stage_reviewer_agent)

class AgyRun:
    """Blocking/background `agy -p` lifecycle with abort and timeout."""
    def __init__(self, *, binary: str, args: list[str], cwd: str, timeout_min: float,
                 details: dict[str, Any], background: bool = False,
                 signal_obj: Any = None, on_partial: Callable[[str], None] | None = None,
                 on_complete: Callable[[dict[str, Any], str], None] | None = None,
                 env: dict[str, str] | None = None) -> None:
        self.binary = binary; self.args = args; self.cwd = cwd; self.timeout_min = timeout_min
        self.details = details; self.background = background; self.signal = signal_obj
        self.on_partial = on_partial; self.on_complete = on_complete; self.env = env
        self.proc: Any = None
        self.cancelled = threading.Event()
        self.aborted = False; self.timed_out = False
        self.answer = ""
        self.future: Future = Future()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "AgyRun":
        self.thread.start(); return self

    def kill(self) -> None:
        self.aborted = True
        self.cancelled.set()
        proc = self.proc
        if proc is not None:
            kill_process_tree(proc, signal.SIGKILL)

    cancel = kill

    def wait(self) -> dict[str, Any]:
        self.thread.join()
        return self.future.result() if self.future.done() else {"content": [{"type": "text", "text": self.answer}], "details": self.details}

    def _read_stderr(self, proc: Any) -> None:
        try:
            if proc.stderr is not None:
                for line in iter(proc.stderr.readline, ""):
                    if line and len(self.details.get("stderr", "")) < 65536:
                        self.details["stderr"] += line
                        cid = CONV_ID_RE.search(line)
                        if cid and not self.details.get("conversationId"):
                            self.details["conversationId"] = cid.group(0)
        except Exception:
            pass

    def _run(self) -> None:
        started = time.time() * 1000
        self.details["startAt"] = started
        try:
            self.proc = spawn_detached([self.binary, *self.args], cwd=self.cwd, env=self.env)
            try: self.proc.stdin.close()
            except Exception: pass
        except Exception as exc:
            self.details["exitCode"] = -1
            self.details["stderr"] = redact_text(str(exc))
            self._complete(""); return
        err_thread = threading.Thread(target=self._read_stderr, args=(self.proc,), daemon=True)
        err_thread.start()
        timer = threading.Timer(max(0.001, self.timeout_min * 60), self._on_timeout)
        timer.daemon = True
        timer.start()
        stop_watch = threading.Event()
        def watch() -> None:
            while not stop_watch.is_set() and self.proc is not None and self.proc.poll() is None:
                if self.cancelled.is_set() or (self.signal is not None and _signal_aborted(self.signal)):
                    if not self.aborted:
                        self.aborted = True
                    kill_process_tree(self.proc, signal.SIGKILL)
                    return
                stop_watch.wait(0.05)
        watch_thread = threading.Thread(target=watch, daemon=True)
        watch_thread.start()
        sanitizer = StreamSanitizer(); chunks: list[str] = []
        last_status = time.time()
        try:
            if self.proc.stdout is not None:
                for line in iter(self.proc.stdout.readline, ""):
                    if self.cancelled.is_set() or (self.signal is not None and _signal_aborted(self.signal)):
                        if not self.aborted:
                            self.aborted = True
                        if self.proc.poll() is None:
                            kill_process_tree(self.proc, signal.SIGKILL)
                        break
                    cid = CONV_ID_RE.search(line)
                    if cid and not self.details.get("conversationId"):
                        self.details["conversationId"] = cid.group(0)
                    out = sanitizer.push(line)
                    if out:
                        chunks.append(out)
                        if not self.background and self.on_partial and time.time() - last_status > 1.0:
                            partial = "".join(chunks)
                            self.on_partial(f"(running {int((time.time() * 1000 - started) / 1000)}s)\n…{partial[-160:]}")
                            last_status = time.time()
            flushed = sanitizer.flush()
            if flushed: chunks.append(flushed)
        except Exception as exc:
            self.details["stderr"] = self.details.get("stderr", "") + "\n" + str(exc)
        timer.cancel(); stop_watch.set()
        try:
            code = self.proc.poll()
            if code is None:
                try: code = self.proc.wait(timeout=2)
                except Exception:
                    kill_process_tree(self.proc, signal.SIGKILL); code = -9
        except Exception:
            code = -1
        err_thread.join(timeout=0.5)
        for s in (self.proc.stdout, self.proc.stderr):
            try:
                if s: s.close()
            except Exception: pass
        self.details["exitCode"] = code
        self._complete(sanitize_system_message("".join(chunks)).strip())

    def _on_timeout(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        self.timed_out = True
        kill_process_tree(self.proc, signal.SIGKILL)

    def _complete(self, text: str) -> None:
        self.answer = text
        started = self.details.get("startAt", time.time() * 1000)
        self.details["durationMs"] = int(time.time() * 1000 - started)
        self.details["aborted"] = self.aborted
        self.details["timedOut"] = self.timed_out
        self.details["stderr"] = redact_text(str(self.details.get("stderr", "")))
        self.details["empty"] = not bool(text)
        final = shape_final_text(self.details, text, self.timeout_min, self.background, self.on_complete)
        if self.on_complete:
            try: self.on_complete(self.details, final)
            except Exception: pass
        self.future.set_result({"content": [{"type": "text", "text": final}], "details": dict(self.details),
                                "answer": text})


def _signal_aborted(sig: Any) -> bool:
    try:
        if callable(sig):
            return bool(sig())
        if hasattr(sig, "is_set"):
            return bool(sig.is_set())
        return bool(sig.aborted)
    except Exception:
        return False


def shape_final_text(details: dict[str, Any], answer: str, timeout_min: float, background: bool = False,
                     on_complete: Any = None) -> str:
    body = sanitize_system_message(answer or "").strip()
    notes: list[str] = []
    if details.get("timedOut"):
        notes.append(f"agy exceeded the {timeout_min:g}m timeout and was killed")
    elif details.get("aborted"):
        notes.append("agy was aborted")
    if not body:
        details["empty"] = True
        stderr = redact_text(str(details.get("stderr", "")).strip())
        if details.get("exitCode") not in (0, None) or stderr:
            note = f"agy exited with status {details.get('exitCode')}"
            if stderr:
                note += f": {stderr[-2000:]}"
            notes.append(note)
        else:
            notes.append("agy returned an empty response")
    text = body
    if notes:
        prefix = "\n".join(f"[{n}]" for n in notes)
        text = (prefix + "\n\n" + body).strip() if body else prefix
    cid = details.get("conversationId")
    if cid and not background:
        text += f"\n\n[agy conversationId: {cid} - pass as conversationId to continue this conversation]"
    return text


def execute_ask_antigravity(params: dict[str, Any], *, config: Any, cwd: str,
                            catalog: Any = None, binary: str = "agy", runtime: Any = None,
                            background_registry: BackgroundAskRegistry | None = None,
                            signal_obj: Any = None, on_update: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    prompt = params.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return {"content": [{"type": "text", "text": "prompt is required and must be non-empty."}], "details": empty_details()}
    model = params.get("model") if isinstance(params.get("model"), str) else getattr(config, "default_model", "")
    if model.strip().startswith("-"):
        return {"content": [{"type": "text", "text": f'model value "{model}" starts with "-" - not a valid model id.'}],
                "details": empty_details(model)}
    thinking = params.get("thinking") if isinstance(params.get("thinking"), str) else None
    effort = params.get("effort") if isinstance(params.get("effort"), str) else None
    if thinking is not None and effort is not None and thinking != effort:
        return {"content": [{"type": "text", "text": "thinking and effort are synonyms for the same knob - pass one, not both with different values."}],
                "details": empty_details(model)}
    resolved = resolve_ask_model(model, thinking or effort, config, catalog)
    if getattr(config, "read_only", False):
        return {"content": [{"type": "text", "text": "readOnly is on: AskAntigravity is refused (fail-closed) . Run /agy readonly off to use this tool."}],
                "details": {**empty_details(model, resolved["model"]), "refused": True}}
    if not Path(cwd).is_dir():
        return {"content": [{"type": "text", "text": f"cwd does not exist or is not a directory: {cwd}"}],
                "details": empty_details(model, resolved["model"])}
    timeout_min = params.get("timeoutMinutes", DEFAULT_TIMEOUT_MIN)
    if not isinstance(timeout_min, (int, float)) or isinstance(timeout_min, bool) or not (0 < timeout_min <= MAX_TIMEOUT_MINUTES):
        return {"content": [{"type": "text", "text": f"timeoutMinutes must be a positive number of minutes up to {MAX_TIMEOUT_MINUTES}."}],
                "details": empty_details(model, resolved["model"])}
    raw_conv = params.get("conversationId")
    conv_id = raw_conv if isinstance(raw_conv, str) and CONV_ID_RE.search(raw_conv) else None
    mode = params.get("mode") if params.get("mode") in ("plan", "accept-edits") else ("plan" if getattr(config, "mode", "accept-edits") == "plan" else "accept-edits")
    use_digest = params.get("digest") if isinstance(params.get("digest"), bool) else mode == "plan"
    reviewer = None
    if mode == "plan":
        try: reviewer = stage_reviewer_agent(ask_agents_root())
        except Exception: reviewer = None
    final_prompt = build_final_prompt(prompt, mode, use_digest, reviewer is not None)
    args = build_agy_args(final_prompt, cwd=cwd, model=resolved["model"], mode=mode,
                          skip_permissions=getattr(config, "skip_permissions", True),
                          effort=resolved.get("effort"), conversation_id=conv_id,
                          agent=reviewer["name"] if reviewer else None)
    details = empty_details(model, resolved["model"])
    details.update({"thinking": resolved.get("thinking"), "mode": mode, "digest": use_digest,
                    "background": bool(params.get("background", False))})
    restore = None
    try:
        from bridge_slices.mcp.registration import acquire_bridge_suppression
        restore = acquire_bridge_suppression()
    except Exception:
        restore = None
    def cleanup() -> None:
        cleanup_reviewer_agent(reviewer)
        if callable(restore):
            try: restore()
            except Exception: pass
    on_update_fn = None
    if on_update:
        def on_update_fn(text: str) -> None:
            try: on_update({"content": [{"type": "text", "text": text}], "details": dict(details)})
            except Exception: pass
    def on_complete(d: dict[str, Any], final: str) -> None:
        cleanup()
    run = AgyRun(binary=binary, args=args, cwd=cwd, timeout_min=float(timeout_min), details=details,
                 background=bool(params.get("background", False)), signal_obj=signal_obj,
                 on_partial=on_update_fn, on_complete=on_complete)
    if params.get("background", False) and background_registry is not None:
        run_id = background_registry.start(run)
        details["runId"] = run_id
        return {"content": [{"type": "text", "text": f"ask-antigravity running in background ({run_id}); use AskAntigravity background stop or wait for completion."}],
                "details": details, "background": True, "runId": run_id}
    run.start()
    return run.wait()


def run_ask_blocking(params: dict[str, Any], *, config: Any, cwd: str, catalog: Any = None,
                     binary: str = "agy", signal_obj: Any = None) -> dict[str, Any]:
    return execute_ask_antigravity(params, config=config, cwd=cwd, catalog=catalog, binary=binary, signal_obj=signal_obj)
