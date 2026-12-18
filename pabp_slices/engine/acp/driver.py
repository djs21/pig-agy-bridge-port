"""AcpDriver: ACP turn engine implementing the shared TurnDriver surface."""
from __future__ import annotations

import json
import threading
import time
import uuid
from concurrent.futures import Future
from typing import Any, Callable

from pabp_slices.engine.acp.connection import AcpConnection
from pabp_slices.engine.acp.driver_state import ActiveTurn as _ActiveTurn, acp_mode
from pabp_slices.engine.acp.events import TextAccumulator, map_stop_reason, map_update
from pabp_slices.engine.acp.usage_estimate import estimate_tokens, synthesize_usage
from pabp_slices.engine.types import DriverSnapshot, TurnHandle, TurnOutcome, TurnRequest, zero_usage

LIFECYCLE_LIMIT = 24


class AcpDriver:
    def __init__(self, **opts: Any) -> None:
        self.opts = opts
        self._state = "idle"
        self._conn: AcpConnection | None = None
        self._queue_tail = threading.Lock()
        self._lifecycle: list[dict[str, Any]] = []
        self._stats = {"spawns": 0, "turns": 0, "sessionsCreated": 0, "sessionsLoaded": 0, "kills": 0}
        self._active: _ActiveTurn | None = None
        self._last_session_id: str | None = None
        self._server_version: str | None = None

    def log(self, msg: str, data: Any = None) -> None:
        fn = self.opts.get("log")
        if callable(fn):
            try:
                fn(msg, data)
            except Exception:
                pass

    def _record(self, event: str, **data: Any) -> None:
        entry = {"event": event, "at": time.time(), **data}
        self._lifecycle.append(entry)
        if len(self._lifecycle) > LIFECYCLE_LIMIT:
            del self._lifecycle[: len(self._lifecycle) - LIFECYCLE_LIMIT]

    def _resolve(self, key: str, default: Any = None) -> Any:
        value = self.opts.get(key, default)
        try:
            return value() if callable(value) else value
        except Exception:
            return default

    def _session_op_timeout_ms(self) -> int:
        return int(self._resolve("sessionOpTimeoutMs", 20000) or 20000)

    def _permission_policy(self) -> str:
        fn = self.opts.get("permissionPolicy")
        try:
            policy = fn() if callable(fn) else (fn or "deny")
        except Exception:
            policy = "deny"
        return policy if policy in ("auto", "deny") else "deny"

    def _connection(self) -> AcpConnection:
        if self._conn and self._conn.alive:
            return self._conn
        if self._conn:
            self._conn.kill()
        bin_args = self._resolve("binArgs", ["acp"]) or ["acp"]
        lean = self._resolve("leanAgent")
        conn = AcpConnection(
            bin=self._resolve("bin"),
            binArgs=list(bin_args),
            cwd=self.opts.get("cwd") or "/",
            isolateHome=self.opts.get("isolateHome"),
            leanAgent=lean,
            extraEnv=self.opts.get("extraEnv"),
            mcpServers=self.opts.get("mcpServers"),
            permissions=self._opts_permissions,
            onPermissionRequest=self.opts.get("onPermissionRequest"),
            permissionParkMs=self.opts.get("permissionParkMs"),
            sessionOpTimeoutMs=self._session_op_timeout_ms,
            log=self.log,
            onUpdate=self._on_update,
            onExit=self._on_exit,
        )
        self._record("spawn", bin=str(self._resolve("bin")))
        self._stats["spawns"] += 1
        self._state = "starting"
        conn.start()
        self._conn = conn
        self._server_version = conn.server_version()
        self._state = "ready"
        self._record("initialized", version=self._server_version)
        return conn

    def _opts_permissions(self) -> str:
        # Parity with src/acp/driver.ts: skipPermissions auto-allows unless the
        # approval gate is active; otherwise the standing policy decides.
        if "permissions" in self.opts:
            val = self._resolve("permissions", "deny")
            return val if val in ("auto", "deny") else "deny"
        active = self._active
        request = active.request if active is not None else None
        skip = bool(getattr(request, "skip_permissions", False)) if request is not None else False
        if skip and not self._resolve("gateActive", False):
            return "auto"
        return self._permission_policy()

    def _on_exit(self, info: dict[str, Any]) -> None:
        self._record("exit", code=info.get("code"), signal=info.get("signal"))
        self._state = "idle"
        active = self._active
        if active and not active.closed:
            self._settle(active, TurnOutcome(status="ERROR", error="ACP connection exited",
                                             response=active.response.text))

    def _on_update(self, session_id: str | None, update: Any) -> None:
        active = self._active
        if active is None or active.closed or active.session_id != session_id:
            return
        mapped = map_update(update)
        if not mapped:
            return
        kind = mapped["kind"]
        if kind == "text":
            delta = mapped.get("delta") or ""
            out = active.response.append(delta)
            if out:
                self._activity(active, {"kind": "text", "delta": out})
        elif kind == "thought":
            delta = mapped.get("delta") or ""
            if delta:
                self._activity(active, {"kind": "thought", "delta": delta})
        elif kind == "usage":
            active.usage = active.usage or {"input": 0, "output": 0, "totalTokens": 0}
            active.outcome.usage = active.outcome.usage
        elif kind == "tool_start":
            active.tool_calls[mapped["toolCallId"]] = mapped
            self._activity(active, mapped)
        elif kind in ("tool_done", "tool_error"):
            if kind == "tool_error":
                active.last_tool_error = {"name": str(mapped.get("name") or ""), "message": mapped.get("message") or ""}
            self._activity(active, mapped)
        self._reset_idle_timer(active)

    def _activity(self, active: _ActiveTurn, item: dict[str, Any]) -> None:
        with active.cond:
            active.activity_queue.append(item)
            active.cond.notify_all()
        cb = self.opts.get("onActivity")
        if callable(cb):
            try:
                cb(item)
            except Exception as exc:
                self.log("on-activity-error", {"message": str(exc)})

    def _settle(self, active: _ActiveTurn, outcome: TurnOutcome) -> None:
        with active.cond:
            if active.closed:
                return
            active.closed = True
            if active.overall_timer:
                active.overall_timer.cancel()
            if active.idle_timer:
                active.idle_timer.cancel()
            active.outcome = outcome
            active.cond.notify_all()
        if not active.future.done():
            active.future.set_result(outcome)

    def start(self) -> None:
        self._connection()

    def warm(self) -> None:
        self._connection()

    def snapshot(self) -> DriverSnapshot:
        conn = self._conn
        return DriverSnapshot(conversation_id=self._last_session_id,
                              alive=bool(conn and conn.alive),
                              lifecycle=list(self._lifecycle),
                              server_version=self._server_version)

    @property
    def stats(self) -> dict[str, int]:
        return dict(self._stats)

    @property
    def state(self) -> str:
        return self._state

    def resolve_model(self, requested: str, catalog: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        catalog = catalog or []
        for entry in catalog:
            if requested in (entry.get("id"), entry.get("full")):
                return entry
        return catalog[0] if catalog else {"id": requested, "full": requested}

    def _apply_config(self, conn: AcpConnection, session_id: str, req: TurnRequest) -> None:
        try:
            conn.set_config_option(session_id, "mode", acp_mode(req.mode, req.skip_permissions))
        except Exception as exc:
            self.log("mode-apply-failed", {"message": str(exc)})
        from pabp_slices.turn.model_resolver import apply_session_config, resolve_request
        catalog = self._resolve("catalog", []) or self.opts.get("catalogModels") or []
        entries = self.opts.get("catalog") or catalog
        if not entries:
            config = [("model", req.model)]
            if req.effort and req.effort != "off":
                config.append(("thought_level", req.effort))
            apply_session_config(conn, session_id, {"config": config})
            return
        resolved = resolve_request(req.model, req.effort, entries, self._resolve("defaultModel", None))
        apply_session_config(conn, session_id, resolved)

    def run_turn(self, request: TurnRequest, on_turn_end: Callable[[TurnOutcome], None] | None = None) -> TurnHandle:
        active = _ActiveTurn(request=request, request_id=uuid.uuid4().hex[:12])
        active.original_conv = request.conversation_id  # type: ignore[attr-defined]
        self._active = active
        handle = TurnHandle(active.future, [], cancel=lambda: self.cancel_active())
        self._stats["turns"] += 1
        threading.Thread(target=self._run, args=(active, handle, on_turn_end), daemon=True).start()
        return handle

    def _run(self, active: _ActiveTurn, handle: TurnHandle, on_turn_end: Callable[[TurnOutcome], None] | None) -> None:
        req = active.request
        try:
            conn = self._connection()
            session_id = self._select_session(conn, req)
            active.session_id = session_id
            self._last_session_id = session_id
            self._apply_config(conn, session_id, req)
        except Exception as exc:
            self._settle(active, TurnOutcome(status="ERROR", error=str(exc)))
            if on_turn_end:
                on_turn_end(active.outcome)
            return
        self._arm_timers(active)
        active.prompt_started = True
        try:
            result = conn.prompt(session_id, req.prompt, req.images, req.context_block)
        except Exception as exc:
            if active.aborted:
                self._settle(active, TurnOutcome(status="ERROR", aborted=True,
                                                 error="turn aborted", conversation_id=session_id,
                                                 response=active.response.text))
            else:
                self._settle(active, TurnOutcome(status="ERROR", error=str(exc),
                                                 conversation_id=session_id,
                                                 response=active.response.text))
            if on_turn_end:
                on_turn_end(active.outcome)
            return
        flushed = active.response.flush() or ""
        if flushed:
            self._activity(active, {"kind": "text", "delta": flushed})
        mapped = map_stop_reason(result.get("stopReason"))
        usage = result.get("usage")
        if usage is None:
            mode = self._resolve("usageEstimate", "estimate")
            usage = synthesize_usage(mode=mode, prompt=req.prompt,
                                     input_tokens=None if mode != "off" else None,
                                     text_tokens=estimate_tokens(active.response.text),
                                     context_text="")
        outcome = TurnOutcome(
            status=mapped["status"], response=active.response.text,
            error=mapped.get("error"), conversation_id=session_id, usage=usage,
            aborted=bool(mapped.get("aborted") or active.aborted),
            stop_reason=result.get("stopReason"),
            model_output_seen=bool(active.response.text),
        )
        self._settle(active, outcome)
        if on_turn_end:
            try:
                on_turn_end(outcome)
            except Exception as exc:
                self.log("on-turn-end-error", {"message": str(exc)})

    def _select_session(self, conn: AcpConnection, req: TurnRequest) -> str:
        if req.conversation_id:
            if conn.reuse_session(req.conversation_id):
                self._record("session-reuse", sessionId=req.conversation_id)
                return req.conversation_id
            try:
                conn.load_session(req.conversation_id, req.cwd)
                self._stats["sessionsLoaded"] += 1
                self._record("session-load", sessionId=req.conversation_id)
                return req.conversation_id
            except Exception as exc:
                self.log("session-load-error", {"message": str(exc)})
                conn.drop_session(req.conversation_id)
        sid = conn.new_session(req.cwd)["sessionId"]
        self._stats["sessionsCreated"] += 1
        self._record("session-new", sessionId=sid)
        return sid

    def _arm_timers(self, active: _ActiveTurn) -> None:
        req = active.request
        timeout_min = req.timeout_min if req.timeout_min and req.timeout_min > 0 else 0
        if timeout_min > 0:
            active.deadline = time.monotonic() + timeout_min * 60
            self._set_overall(active, timeout_min * 60)
        inactivity = req.inactivity_min if req.inactivity_min and req.inactivity_min > 0 else 5
        self._set_idle(active, inactivity * 60)

    def _set_overall(self, active: _ActiveTurn, seconds: float) -> None:
        if active.overall_timer:
            active.overall_timer.cancel()
        active.remaining_ms = seconds * 1000
        active.overall_timer = threading.Timer(seconds, self._on_overall_timeout, args=(active,))
        active.overall_timer.daemon = True
        active.overall_timer.start()

    def _set_idle(self, active: _ActiveTurn, seconds: float) -> None:
        if active.idle_timer:
            active.idle_timer.cancel()
        active.idle_timer = threading.Timer(seconds, self._on_idle_timeout, args=(active,))
        active.idle_timer.daemon = True
        active.idle_timer.start()

    def _reset_idle_timer(self, active: _ActiveTurn) -> None:
        if active.closed:
            return
        req = active.request
        inactivity = req.inactivity_min if req.inactivity_min and req.inactivity_min > 0 else 5
        self._set_idle(active, inactivity * 60)

    def pause_budget_for_park(self, active: _ActiveTurn) -> None:
        now = time.monotonic()
        if active.overall_timer:
            active.overall_timer.cancel()
            active.overall_timer = None
        if active.deadline is not None:
            active.remaining_ms = max(0.0, (active.deadline - now) * 1000)
        elif active.remaining_ms is not None:
            active.remaining_ms = None
        active.park_started = now
        active.parks += 1
        if active.idle_timer:
            active.idle_timer.cancel(); active.idle_timer = None

    def resume_budget_after_park(self, active: _ActiveTurn) -> None:
        if active.remaining_ms is not None:
            remaining = max(0.0, active.remaining_ms / 1000)
            active.deadline = time.monotonic() + remaining
            self._set_overall(active, remaining)
        active.park_started = None
        req = active.request
        inactivity = req.inactivity_min if req.inactivity_min and req.inactivity_min > 0 else 5
        self._set_idle(active, inactivity * 60)

    def _on_overall_timeout(self, active: _ActiveTurn) -> None:
        if active.closed:
            return
        self._abort_turn(active, "timer", "turn timed out")

    def _on_idle_timeout(self, active: _ActiveTurn) -> None:
        if active.closed:
            return
        self._abort_turn(active, "timer", "turn stalled (no activity)")

    def _abort_turn(self, active: _ActiveTurn, by: str, message: str) -> None:
        active.aborted = True
        active.aborted_by = by
        conn = self._conn
        if conn and active.prompt_started and active.session_id:
            try:
                conn.cancel(active.session_id)
            except Exception:
                pass
        if not active.prompt_started:
            self._settle(active, TurnOutcome(status="ERROR", aborted=True, error=message,
                                             response=active.response.text, deadline=by))

    def cancel_active(self) -> None:
        active = self._active
        if active and not active.closed:
            self._abort_turn(active, "signal", "turn aborted")

    def abort(self) -> None:
        self.cancel_active()

    def close(self) -> None:
        self.cancel_active()
        conn = self._conn
        if conn:
            conn.kill()
            self._stats["kills"] += 1
        self._conn = None
        self._state = "closed"
