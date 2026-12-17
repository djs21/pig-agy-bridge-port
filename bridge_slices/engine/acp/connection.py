"""ACP connection: spawns `agy acp`, owns JSON-RPC and protocol methods."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from bridge_kernel.process import kill_process_tree, spawn_detached
from bridge_kernel.redact import redact_text
from bridge_slices.engine.acp.events import frame_carries_usage
from bridge_slices.engine.acp.frame_pack import build_prompt_blocks
from bridge_slices.engine.acp.home import remove_staged_agy_home, stage_session_home
from bridge_slices.engine.acp.jsonrpc import (JsonRpcError, JsonRpcResponseError, JsonRpcSession,
                                       JsonRpcTimeoutError)
from bridge_slices.engine.acp.usage import parse_acp_turn_usage
from bridge_slices.engine.acp.errors import AcpAuthError, translate_error
from bridge_slices.engine.acp.permissions import answer_permission, permission_tool_identity

INIT_TIMEOUT_MS = 30_000
SESSION_OP_TIMEOUT_MS = 20_000
PERMISSION_PARK_MS = 480_000



class AcpConnection:
    def __init__(self, opts: dict[str, Any] | None = None, **kwargs: Any) -> None:
        merged: dict[str, Any] = {}
        if isinstance(opts, dict):
            merged.update(opts)
        merged.update(kwargs)
        self.opts = merged
        self._child: subprocess.Popen | None = None
        self._rpc: JsonRpcSession | None = None
        self._stderr_tail = ""
        self._staged_home: str | None = None
        self._usage_seen = False
        self._exact_usage_seen = False
        self._exited = False
        self._killed = False
        self._suppress_updates = False
        self._update_session_id: str | None = None
        self._held_sessions: set[str] = set()
        self.agent_info: dict[str, Any] | None = None
        self.last_config_options: Any = None
        self._permission_pending: set[Callable[[], None]] = set()
        self._permission_memory: dict[str, str] = {}
        self._lock = threading.Lock()

    def log(self, msg: str, data: Any = None) -> None:
        fn = self.opts.get("log")
        if callable(fn):
            try:
                fn(msg, data)
            except Exception:
                pass

    @property
    def alive(self) -> bool:
        return self._child is not None and not self._exited and not self._killed

    @property
    def pid(self) -> int | None:
        return self._child.pid if self._child else None

    @property
    def stderr_tail(self) -> str:
        return redact_text(self._stderr_tail)

    @property
    def usage_seen(self) -> bool:
        return self._usage_seen

    @property
    def exact_usage_seen(self) -> bool:
        return self._exact_usage_seen

    def server_version(self) -> str | None:
        v = self.agent_info.get("version") if isinstance(self.agent_info, dict) else None
        return v if isinstance(v, str) else None

    @property
    def update_suppression(self) -> bool:
        return self._suppress_updates

    @update_suppression.setter
    def update_suppression(self, flag: bool) -> None:
        self._suppress_updates = bool(flag)

    def _session_op_timeout_ms(self) -> int:
        opt = self.opts.get("sessionOpTimeoutMs")
        resolved = opt() if callable(opt) else opt
        if isinstance(resolved, (int, float)) and resolved > 0:
            return int(resolved)
        return SESSION_OP_TIMEOUT_MS

    def start(self) -> None:
        if self._child is not None:
            return
        args = list(self.opts.get("binArgs") or [])
        iso = self.opts.get("isolateHome")
        lean = self.opts.get("leanAgent")
        if lean and not iso:
            raise RuntimeError("lean agent mode requires an isolated home (isolateHome)")
        if iso:
            iso_opts = iso if isinstance(iso, dict) else {}
            self._staged_home = stage_session_home(
                gemini_home=iso_opts.get("geminiHome"), parent_dir=iso_opts.get("parentDir"))
            if lean:
                try:
                    self._stage_lean_agent(lean)
                except Exception:
                    self._release_home()
                    raise
            args.extend(["--gemini-dir", self._staged_home])
        try:
            child = spawn_detached([self.opts["bin"], *args], cwd=self.opts.get("cwd"),
                                   env=self.opts.get("extraEnv"))
        except Exception:
            self._release_home()
            raise
        self._child = child
        rpc = JsonRpcSession(
            send=self._write,
            on_request=self._on_server_request,
            on_notification=self._on_notification,
            on_parse_error=lambda line: self.log("parse-error", {"line": line}),
            on_overflow=self._on_overflow,
        )
        self._rpc = rpc
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        threading.Thread(target=self._pump_stderr, daemon=True).start()
        threading.Thread(target=self._wait_child, daemon=True).start()
        result = self.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
        }, INIT_TIMEOUT_MS)
        info = result.get("agentInfo") if isinstance(result, dict) else None
        if isinstance(info, dict):
            self.agent_info = info
        self.log("initialized", {"version": self.server_version()})

    def _stage_lean_agent(self, lean: Any) -> None:
        if not isinstance(lean, dict) or not self._staged_home:
            return
        name, body = lean.get("name", ""), lean.get("body", "")
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$", str(name)):
            raise ValueError("invalid lean agent name")
        agents = Path(self._staged_home) / "agents"
        agents.mkdir(mode=0o700, exist_ok=True)
        target = agents / f"{name}.md"
        target.write_text(str(body), encoding="utf-8")
        os.chmod(target, 0o600)
        self.opts.setdefault("binArgs", []).extend(["--agent", name])

    def _pump_stdout(self) -> None:
        child = self._child
        if not child or not child.stdout:
            return
        try:
            for line in iter(child.stdout.readline, ""):
                if self._rpc:
                    self._rpc.feed(line)
        except Exception as exc:
            self.log("stdout-error", {"message": redact_text(str(exc))})

    def _pump_stderr(self) -> None:
        child = self._child
        if not child or not child.stderr:
            return
        try:
            for chunk in iter(lambda: child.stderr.read(4096), ""):
                self._stderr_tail = (self._stderr_tail + chunk)[-8192:]
        except Exception:
            pass

    def _wait_child(self) -> None:
        child = self._child
        if not child:
            return
        code = child.wait()
        if self._exited:
            return
        where = f"code {code}" if code is not None else ""
        tail = redact_text(self._stderr_tail.strip())
        detail = ": ".join(p for p in (where, tail or "process gone") if p)
        self._finish(detail, code, None)

    def _on_overflow(self, detail: str) -> None:
        self.log("frame-overflow", {"detail": detail})
        self._finish(f"stdout frame overflow: {detail}")
        if self._child and os.name != "nt":
            kill_process_tree(self._child, signal.SIGKILL)

    def _write(self, frame: str) -> None:
        child = self._child
        stdin = child.stdin if child else None
        if not stdin or self._exited or getattr(stdin, "closed", False):
            self.abort_all("connection closed")
            return
        try:
            self._lock.acquire()
            stdin.write(frame + "\n")
            stdin.flush()
        except (OSError, ValueError) as exc:
            self.log("write-failed", {"message": redact_text(str(exc))})
            self.abort_all("connection closed")
        finally:
            if self._lock.locked():
                try:
                    self._lock.release()
                except RuntimeError:
                    pass

    def abort_all(self, reason: str) -> None:
        if self._rpc:
            self._rpc.abort_all(reason)

    def kill(self) -> None:
        if self._killed:
            return
        self._killed = True
        self.abort_all("connection killed")
        child = self._child
        if not child or self._exited:
            return
        self.log("kill", {"pid": child.pid or "?"})
        try:
            if os.name != "nt":
                os.killpg(os.getpgid(child.pid), signal.SIGTERM)
            else:
                child.terminate()
        except (ProcessLookupError, OSError):
            return

        def force() -> None:
            time.sleep(0.75)
            if not self._exited:
                kill_process_tree(child, signal.SIGKILL)
        threading.Thread(target=force, daemon=True).start()

    def _finish(self, reason: str, code: int | None = None, sig: Any = None) -> None:
        if self._exited:
            return
        self._exited = True
        for deny in list(self._permission_pending):
            try:
                deny()
            except Exception:
                pass
        self._permission_pending.clear()
        self.abort_all(f"connection exited: {reason or 'process gone'}")
        self._release_home()
        fn = self.opts.get("onExit")
        if callable(fn):
            try:
                fn({"code": code, "signal": sig, "stderrTail": redact_text(self._stderr_tail)})
            except Exception:
                pass

    def _release_home(self) -> None:
        if self._staged_home:
            remove_staged_agy_home(self._staged_home)
        self._staged_home = None

    def _on_server_request(self, method: str, params: Any) -> Any:
        if method == "session/request_permission":
            return self._answer_permission(params if isinstance(params, dict) else {})
        self.log("unsupported-server-request", {"method": method})
        raise RuntimeError(f"client capability not enabled: {method}")

    def _permission_policy(self) -> str:
        fn = self.opts.get("permissions")
        try:
            return fn() if callable(fn) else (fn or "deny")
        except Exception:
            return "deny"

    def _answer_permission(self, params: dict[str, Any]) -> dict[str, Any]:
        return answer_permission(self, params)

    def _on_notification(self, method: str, params: Any) -> None:
        if method == "session/update":
            if not self._usage_seen and frame_carries_usage(params):
                self._usage_seen = True
            if self._suppress_updates:
                return
            p = params if isinstance(params, dict) else {}
            sid = p.get("sessionId") if isinstance(p.get("sessionId"), str) else self._update_session_id
            fn = self.opts.get("onUpdate")
            if callable(fn):
                fn(sid, p.get("update"))
            return
        if method == "auth_required":
            self.log("auth-required", params)
            return
        self.log("notification", {"method": method})

    def request(self, method: str, params: Any = None, timeout_ms: int | None = None) -> Any:
        if not self._rpc or not self.alive:
            raise RuntimeError("ACP connection is not running")
        try:
            return self._rpc.request(method, params, timeout_ms)
        except JsonRpcTimeoutError as exc:
            self.log("session-op-timeout", {"method": method, "timeoutMs": timeout_ms})
            raise translate_error(method, exc) from exc
        except Exception as exc:
            raise translate_error(method, exc) from exc

    def _mcp_servers(self) -> list[dict[str, Any]]:
        fn = self.opts.get("mcpServers")
        try:
            result = fn() if callable(fn) else []
            return result if isinstance(result, list) else []
        except Exception:
            return []

    def new_session(self, cwd: str) -> dict[str, str]:
        result = self.request("session/new", {"cwd": cwd, "mcpServers": self._mcp_servers()},
                              self._session_op_timeout_ms())
        session_id = result.get("sessionId") if isinstance(result, dict) else None
        if not isinstance(session_id, str) or not session_id:
            raise RuntimeError("ACP session/new returned no sessionId")
        self._update_session_id = session_id
        self._held_sessions.add(session_id)
        self.last_config_options = result.get("configOptions") if isinstance(result, dict) else None
        return {"sessionId": session_id}

    def reuse_session(self, session_id: str) -> bool:
        if session_id not in self._held_sessions:
            return False
        self._update_session_id = session_id
        return True

    def drop_session(self, session_id: str) -> None:
        self._held_sessions.discard(session_id)

    def load_session(self, session_id: str, cwd: str) -> None:
        self._update_session_id = session_id
        self._suppress_updates = True
        try:
            result = self.request("session/load", {"sessionId": session_id, "cwd": cwd,
                                                   "mcpServers": self._mcp_servers()},
                                  self._session_op_timeout_ms())
            self.last_config_options = result.get("configOptions") if isinstance(result, dict) else None
            self._held_sessions.add(session_id)
        finally:
            self._suppress_updates = False

    def set_config_option(self, session_id: str, config_id: str, value: str) -> None:
        result = self.request("session/set_config_option", {"sessionId": session_id,
                                                            "configId": config_id,
                                                            "value": value},
                              self._session_op_timeout_ms())
        if isinstance(result, dict):
            self.last_config_options = result.get("configOptions")

    def prompt(self, session_id: str, text: str, images: list[dict[str, str]] | None = None,
               context_block: dict[str, str] | None = None) -> dict[str, Any]:
        blocks = build_prompt_blocks(text, images or [], context_block)
        result = self.request("session/prompt", {"sessionId": session_id, "prompt": blocks})
        stop_reason = result.get("stopReason") if isinstance(result, dict) else None
        if not isinstance(stop_reason, str):
            raise RuntimeError("ACP session/prompt returned no stopReason")
        parsed = parse_acp_turn_usage(result.get("usage") if isinstance(result, dict) else None)
        if parsed is not None:
            self._usage_seen = True
            self._exact_usage_seen = True
        out: dict[str, Any] = {"stopReason": stop_reason}
        if parsed is not None:
            out["usage"] = parsed
        return out

    def cancel(self, session_id: str) -> None:
        if not self._rpc or not self.alive:
            raise RuntimeError("ACP connection is not running")
        self._rpc.notify("session/cancel", {"sessionId": session_id})
        for cancel in list(self._permission_pending):
            cancel()

    def close_session(self, session_id: str) -> None:
        self.request("session/close", {"sessionId": session_id}, self._session_op_timeout_ms())

