"""Stream-json fallback engine driver for the agy CLI."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
import uuid
from concurrent.futures import Future
from typing import Any, Callable

from bridge_kernel.process import kill_process_tree, spawn_detached
from bridge_kernel.redact import redact_text
from bridge_slices.engine.acp.events import TextAccumulator
from bridge_slices.engine.stream_json.sanitizer import sanitize_system_message
from bridge_slices.engine.types import AgyUsage, DriverSnapshot, TurnHandle, TurnOutcome, TurnRequest, zero_usage


def build_stream_json_args(request: TurnRequest, *, mcp_config_dir: str | None = None,
                           hooks_dir: str | None = None) -> list[str]:
    args: list[str] = []
    if request.cwd:
        args.extend(["--add-dir", request.cwd])
    if mcp_config_dir:
        args.extend(["--add-dir", mcp_config_dir])
    if hooks_dir:
        args.extend(["--add-dir", hooks_dir])
    if request.model:
        args.extend(["--model", request.model])
    if request.effort and request.effort != "off":
        args.extend(["--effort", request.effort])
    args.extend(["--mode", request.mode or "accept-edits"])
    if request.skip_permissions:
        args.append("--dangerously-skip-permissions")
    if request.agent:
        args.extend(["--agent", request.agent])
    if request.conversation_id:
        args.extend(["--conversation", request.conversation_id])
    args.extend(["--input-format", "stream-json", "--output-format", "stream-json", "--disable-slash-commands"])
    return args


def parse_stream_line(line: str) -> dict[str, Any] | None:
    text = line.strip()
    if not text:
        return None
    if "Opening in existing browser session." in text:
        text = text.split("Opening in existing browser session.", 1)[1].strip()
        if not text:
            return None
    # Repair lines with a noise fragment glued before JSON.
    if not text.startswith("{") and "{" in text:
        text = text[text.index("{"):]
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def usage_from_stream(value: Any) -> AgyUsage | None:
    if not isinstance(value, dict):
        return None
    def num(key: str) -> int | None:
        v = value.get(key)
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None
    if all(num(k) is None for k in ("input_tokens", "output_tokens", "total_tokens")):
        return None
    return AgyUsage(input_tokens=num("input_tokens"), output_tokens=num("output_tokens"),
                    thinking_tokens=num("thinking_tokens"), cache_read_tokens=num("cache_read_tokens"),
                    total_tokens=num("total_tokens"))


class _Turn:
    def __init__(self, request: TurnRequest) -> None:
        self.request = request
        self.future: Future = Future()
        self.cond = threading.Condition()
        self.closed = False
        self.response = TextAccumulator()
        self.raw_text = ""
        self.conversation_id: str | None = request.conversation_id
        self.outcome = TurnOutcome()
        self.proc: subprocess.Popen | None = None
        self.aborted = False
        self.overall_timer: threading.Timer | None = None
        self.idle_timer: threading.Timer | None = None
        self.saw_result = False
        self.error_text: str | None = None
        self.usage: AgyUsage | None = None


class StreamJsonDriver:
    def __init__(self, **opts: Any) -> None:
        self.opts = opts
        self._state = "idle"
        self._active: _Turn | None = None
        self._last_conversation: str | None = None
        self._lifecycle: list[dict[str, Any]] = []
        self._stats = {"spawns": 0, "turns": 0, "kills": 0}
        self._lock = threading.Lock()

    def log(self, msg: str, data: Any = None) -> None:
        fn = self.opts.get("log")
        if callable(fn):
            try:
                fn(msg, data)
            except Exception:
                pass

    def _resolve(self, key: str, default: Any = None) -> Any:
        value = self.opts.get(key, default)
        try:
            return value() if callable(value) else value
        except Exception:
            return default

    def _record(self, event: str, **data: Any) -> None:
        self._lifecycle.append({"event": event, "at": time.time(), **data})
        if len(self._lifecycle) > 24:
            del self._lifecycle[: len(self._lifecycle) - 24]

    def snapshot(self) -> DriverSnapshot:
        return DriverSnapshot(conversation_id=self._last_conversation, alive=self._state != "closed",
                              lifecycle=list(self._lifecycle))

    @property
    def stats(self) -> dict[str, int]:
        return dict(self._stats)

    def run_turn(self, request: TurnRequest, on_turn_end: Callable[[TurnOutcome], None] | None = None) -> TurnHandle:
        turn = _Turn(request)
        self._active = turn
        self._stats["turns"] += 1
        handle = TurnHandle(turn.future, [], cancel=lambda: self.cancel_active())
        threading.Thread(target=self._run, args=(turn, on_turn_end), daemon=True).start()
        return handle

    def _activity(self, item: dict[str, Any]) -> None:
        cb = self.opts.get("onActivity")
        if callable(cb):
            try:
                cb(item)
            except Exception:
                pass

    def _run(self, turn: _Turn, on_turn_end: Callable[[TurnOutcome], None] | None) -> None:
        req = turn.request
        args = ["--add-dir", req.cwd] if req.cwd else []
        extra = self._resolve("binArgs", []) or []
        args = list(extra) + build_stream_json_args(req)
        try:
            proc = spawn_detached([str(self._resolve("bin", "agy")), *args], cwd=req.cwd,
                                  env=self.opts.get("extraEnv"))
        except Exception as exc:
            self._settle(turn, TurnOutcome(status="ERROR", error=str(exc)), on_turn_end)
            return
        turn.proc = proc
        if turn.aborted:
            kill_process_tree(proc, signal.SIGKILL)
        self._stats["spawns"] += 1
        self._state = "running"
        self._record("spawn", pid=proc.pid)
        self._arm_timers(turn)
        prompt = req.prompt
        if req.images:
            from bridge_slices.turn.images import build_image_note
            prompt += "\n\n" + build_image_note([img.get("path", "") for img in req.images])
        if req.context_block:
            prompt = f"{req.context_block.get('text', '')}\n\n---\n\n{prompt}"
        frame = {"event": "user", "message": {"role": "user", "content": [{"type": "text", "text": prompt}]}}
        try:
            proc.stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except (OSError, ValueError) as exc:
            self._settle(turn, TurnOutcome(status="ERROR", error=f"write failed: {exc}"), on_turn_end)
            return
        try:
            if proc.stdout is None:
                raise RuntimeError("stream-json process has no stdout")
            for raw in iter(proc.stdout.readline, ""):
                self._handle_line(turn, raw.strip())
                if turn.saw_result or turn.closed or turn.aborted:
                    if turn.aborted and proc.poll() is None:
                        kill_process_tree(proc, signal.SIGKILL)
                    break
        except Exception as exc:
            turn.error_text = str(exc)
        finally:
            code = proc.poll()
            if code is None and not turn.saw_result and not turn.aborted:
                try:
                    proc.wait(timeout=2)
                except Exception:
                    kill_process_tree(proc, signal.SIGKILL)
            self._finish(turn, on_turn_end)

    def _handle_line(self, turn: _Turn, line: str) -> None:
        msg = parse_stream_line(line)
        if msg is None:
            return
        event = msg.get("event")
        if event == "init":
            init = msg.get("init") if isinstance(msg.get("init"), dict) else {}
            cid = init.get("conversation_id")
            if isinstance(cid, str) and cid:
                turn.conversation_id = cid
        elif event == "step_update":
            upd = msg.get("step_update") if isinstance(msg.get("step_update"), dict) else {}
            self._reset_idle(turn)
            if upd.get("state") == "DONE":
                text = upd.get("response_text")
                if isinstance(text, str) and text:
                    turn.raw_text = text
                usage = usage_from_stream(upd.get("usage"))
                if usage:
                    turn.usage = usage
            elif upd.get("state") == "ACTIVE":
                if upd.get("step_type") == "user_input":
                    return
                delta = upd.get("text_delta")
                if isinstance(delta, str) and delta:
                    sanitized = turn.response.append(sanitize_system_message(delta) if False else delta)
                    if sanitized:
                        self._activity({"kind": "text", "delta": sanitized})
                        cb = self.opts.get("onActivity")  # activity emitted above
                thought = upd.get("thought_text")
                if isinstance(thought, str) and thought:
                    self._activity({"kind": "thought", "delta": thought})
                if upd.get("tool_name"):
                    self._activity({"kind": "tool_start", "toolCallId": f"step-{upd.get('step_index')}",
                                    "name": str(upd.get("tool_name")),
                                    "args": (upd.get("tool_info") or {}).get("parameters", {}),
                                    "payload": (upd.get("tool_info") or {}).get("parameters", {})})
        elif event == "result":
            result = msg.get("result") if isinstance(msg.get("result"), dict) else {}
            turn.saw_result = True
            cid = result.get("conversation_id")
            if isinstance(cid, str) and cid:
                turn.conversation_id = cid
            usage = usage_from_stream(result.get("usage"))
            if usage:
                turn.usage = usage
            response = result.get("response")
            if isinstance(response, str):
                turn.raw_text = response
                current = turn.response.text
                cleaned = sanitize_system_message(response)
                if cleaned.startswith(current) and len(cleaned) > len(current):
                    self._activity({"kind": "text", "delta": cleaned[len(current):]})
            status = str(result.get("status", "")).upper()
            if status not in ("SUCCESS", "OK"):
                turn.error_text = str(result.get("error") or f"stream-json result status {status or 'unknown'}")
            self._record("result", status=status)

    def _arm_timers(self, turn: _Turn) -> None:
        req = turn.request
        timeout_min = req.timeout_min if req.timeout_min and req.timeout_min > 0 else 0
        if timeout_min > 0:
            turn.overall_timer = threading.Timer(timeout_min * 60, self._timeout_turn, args=(turn, "turn timed out"))
            turn.overall_timer.daemon = True
            turn.overall_timer.start()
        inactivity = req.inactivity_min if req.inactivity_min and req.inactivity_min > 0 else 5
        self._reset_idle(turn, inactivity)

    def _reset_idle(self, turn: _Turn, inactivity_min: float | None = None) -> None:
        if turn.closed:
            return
        if turn.idle_timer:
            turn.idle_timer.cancel()
        minutes = inactivity_min or (turn.request.inactivity_min if turn.request.inactivity_min > 0 else 5)
        turn.idle_timer = threading.Timer(minutes * 60, self._timeout_turn, args=(turn, "turn stalled (no activity)"))
        turn.idle_timer.daemon = True
        turn.idle_timer.start()

    def _timeout_turn(self, turn: _Turn, message: str) -> None:
        if turn.closed:
            return
        turn.aborted = True
        turn.error_text = message
        proc = turn.proc
        if proc and proc.poll() is None:
            kill_process_tree(proc, signal.SIGKILL)

    def cancel_active(self) -> None:
        turn = self._active
        if turn is None or turn.closed:
            return
        turn.aborted = True
        self._state = "cancelling"
        proc = turn.proc
        if proc and proc.poll() is None:
            try:
                kill_process_tree(proc, signal.SIGTERM)
            except Exception:
                pass
            turn.error_text = "turn aborted"

    def close(self) -> None:
        self.cancel_active()
        turn = self._active
        if turn and turn.proc and turn.proc.poll() is None:
            kill_process_tree(turn.proc, signal.SIGKILL)
            self._stats["kills"] += 1
        self._state = "closed"

    def _cleanup_proc(self, turn: _Turn) -> None:
        proc = turn.proc
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    kill_process_tree(proc, signal.SIGKILL)
                    self._stats["kills"] += 1
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        pass
        except Exception:
            pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass

    def _finish(self, turn: _Turn, on_turn_end: Callable[[TurnOutcome], None] | None) -> None:
        self._cleanup_proc(turn)
        output = turn.response.flush()
        if output:
            self._activity({"kind": "text", "delta": output})
        raw_text = turn.raw_text if turn.raw_text else turn.response.text
        text = sanitize_system_message(raw_text)
        status = "OK"
        error = None
        if turn.aborted:
            status = "ERROR"
            error = turn.error_text or "turn aborted"
        elif turn.error_text:
            status = "ERROR"
            error = redact_text(turn.error_text)
        elif not turn.saw_result:
            status = "ERROR"
            error = "stream-json process exited before result"
        elif not text and not turn.saw_result:
            status = "ERROR"
            error = "empty stream-json response"
        outcome = TurnOutcome(status=status, response=text, error=error,
                              conversation_id=turn.conversation_id, usage=turn.usage,
                              aborted=turn.aborted, saw_result=turn.saw_result,
                              model_output_seen=bool(text))
        if turn.conversation_id:
            self._last_conversation = turn.conversation_id
        self._settle(turn, outcome, on_turn_end)

    def _settle(self, turn: _Turn, outcome: TurnOutcome,
                on_turn_end: Callable[[TurnOutcome], None] | None = None) -> None:
        with turn.cond:
            if turn.closed:
                return
            turn.closed = True
            if turn.overall_timer:
                turn.overall_timer.cancel()
            if turn.idle_timer:
                turn.idle_timer.cancel()
            turn.outcome = outcome
            turn.cond.notify_all()
        if not turn.future.done():
            turn.future.set_result(outcome)
        self._state = "idle"
        if callable(on_turn_end):
            try:
                on_turn_end(outcome)
            except Exception as exc:
                self.log("on-turn-end-error", {"message": str(exc)})
