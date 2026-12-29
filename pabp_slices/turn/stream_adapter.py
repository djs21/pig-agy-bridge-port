"""pi-ai assistant message event stream adapter shared by stream_simple."""
from __future__ import annotations

import threading
import time
from typing import Any

from pabp_slices.engine.types import AgyUsage, TurnOutcome, zero_usage
from pabp_slices.engine.acp.usage import calculate_cost
from pabp_slices.turn.native_tools import map_agy_tool_to_native

_EMPTY_USAGE = zero_usage
_RT_SEQ = 0
_RT_LOCK = threading.Lock()
NO_OUTPUT = "(agy recorded no output)"


def _next_call_id(kind: str) -> str:
    global _RT_SEQ
    with _RT_LOCK:
        _RT_SEQ += 1
        return f"{kind}-{_RT_SEQ}"


def _is_bridge_server(server: Any) -> bool:
    return isinstance(server, str) and (server == "pi-bridge" or server.startswith("pi-bridge-"))


def _sdk_stream():
    import pig_sdk
    return pig_sdk.create_assistant_message_event_stream()


class StreamEmitter:
    """Builds the assistant message and pushes pi-ai wire events in order."""

    def __init__(self, stream: Any, model: dict[str, Any], *, provider: str = "antigravity",
                 replay: Any = None, native_active: Any = None, round_trips: Any = None,
                 log: Any = None, context_messages: list[dict[str, Any]] | None = None, **_: Any) -> None:
        self.stream = stream
        self.model = model
        self.context_messages = context_messages
        self.message: dict[str, Any] = {
            "role": "assistant", "content": [], "api": model.get("api", "agy-bridge"),
            "provider": model.get("provider") or provider, "model": model.get("id", ""),
            "usage": _EMPTY_USAGE(), "stopReason": "stop", "timestamp": int(time.time() * 1000),
        }
        self.replay = replay
        self.native_active = native_active
        self.round_trips = round_trips
        self.log = log
        self._tool_starts: dict[str, dict[str, Any]] = {}
        self._started = False
        self._block_index: int | None = None
        self._block_kind: str | None = None
        self.terminal = False

    def start(self) -> None:
        if self._started or self.terminal:
            return
        self._started = True
        self.stream.push({"type": "start", "partial": self.message})

    def _close_block(self) -> None:
        if self._block_index is None:
            return
        block = self.message["content"][self._block_index]
        if self._block_kind == "toolCall":
            self.stream.push({"type": "toolcall_end", "contentIndex": self._block_index,
                              "toolCall": block, "partial": self.message})
        elif self._block_kind == "thinking":
            self.stream.push({"type": "thinking_end", "contentIndex": self._block_index,
                              "content": block.get("thinking", ""), "partial": self.message})
        else:
            self.stream.push({"type": "text_end", "contentIndex": self._block_index,
                              "content": block.get("text", ""), "partial": self.message})
        self._block_index = None
        self._block_kind = None

    def _open_block(self, kind: str, initial: dict[str, Any]) -> None:
        self.start()
        self._close_block()
        self.message["content"].append(initial)
        self._block_index = len(self.message["content"]) - 1
        self._block_kind = kind
        if kind == "text":
            self.stream.push({"type": "text_start", "contentIndex": self._block_index, "partial": self.message})
        elif kind == "thinking":
            self.stream.push({"type": "thinking_start", "contentIndex": self._block_index, "partial": self.message})
        elif kind == "toolCall":
            self.stream.push({"type": "toolcall_start", "contentIndex": self._block_index, "partial": self.message})

    def text_delta(self, delta: str) -> None:
        if not delta or self.terminal:
            return
        if self._block_kind != "text":
            self._open_block("text", {"type": "text", "text": ""})
        block = self.message["content"][self._block_index]
        block["text"] += delta
        self.stream.push({"type": "text_delta", "contentIndex": self._block_index,
                          "delta": delta, "partial": self.message})

    def thinking_delta(self, delta: str) -> None:
        if not delta or self.terminal:
            return
        if self._block_kind != "thinking":
            self._open_block("thinking", {"type": "thinking", "thinking": ""})
        block = self.message["content"][self._block_index]
        block["thinking"] += delta
        self.stream.push({"type": "thinking_delta", "contentIndex": self._block_index,
                          "delta": delta, "partial": self.message})

    def tool_use(self, call_id: str, name: str, arguments: Any) -> None:
        if self.terminal:
            return
        import json
        args = arguments if isinstance(arguments, dict) else {}
        self._open_block("toolCall", {"type": "toolCall", "id": call_id, "name": name, "arguments": args})
        encoded = json.dumps(args, ensure_ascii=False)
        self.stream.push({"type": "toolcall_delta", "contentIndex": self._block_index,
                          "delta": encoded, "partial": self.message})
        self._close_block()

    def _park_tool_use(self, call_id: str, name: str, arguments: dict[str, Any]) -> str:
        self.tool_use(call_id, name, arguments)
        self.finish(stop_reason="toolUse")
        return "parked"

    def _active(self, name: str) -> bool:
        if not callable(self.native_active):
            return True
        try:
            return bool(self.native_active(name))
        except Exception:
            return False

    def _track(self, call_id: str, name: str) -> None:
        if self.round_trips is None:
            return
        track = getattr(self.round_trips, "track", None)
        if callable(track):
            track(call_id, name)
        else:
            park = getattr(self.round_trips, "park", None)
            if callable(park):
                park(call_id, name, kind="rt")

    def _park_bridge(self, call_id: str, name: str, args: dict[str, Any]) -> None:
        if self.round_trips is None:
            return
        getter = getattr(self.round_trips, "get", None)
        if callable(getter) and getter(call_id) is not None:
            return
        park = getattr(self.round_trips, "park", None)
        if callable(park):
            park(call_id, name, kind="bridge", args=args)

    def _tool_info(self, item: dict[str, Any]) -> tuple[str, str, dict[str, Any], Any]:
        call_id = item.get("toolCallId") or item.get("call_id") or ""
        entry = self._tool_starts.pop(call_id, None) if isinstance(call_id, str) and call_id else None
        name = item.get("name") or (entry or {}).get("name") or "tool"
        args = item.get("args") if isinstance(item.get("args"), dict) else (entry or {}).get("args")
        server = item.get("mcpServer") or (entry or {}).get("mcpServer")
        return str(name), call_id if isinstance(call_id, str) else "", (args if isinstance(args, dict) else {}), server

    def _tool_done(self, item: dict[str, Any]) -> str:
        name, _call_id, args, server = self._tool_info(item)
        if name == "call_mcp_tool" or _is_bridge_server(server):
            return "continue"
        label = f"[agy tool: {name}]\n"
        if self.replay is None:
            self.thinking_delta(label)
            return "continue"
        self.thinking_delta(label)
        mapped = map_agy_tool_to_native(name, args)
        if mapped is not None and self._active(mapped["tool"]):
            call_id = _next_call_id("nat")
            self._track(call_id, mapped["tool"])
            emit_args = {"reasoning": f"re-exec of agy {name} for display", **mapped["args"]}
            return self._park_tool_use(call_id, mapped["tool"], emit_args)
        if not self._active("antigravity"):
            if callable(self.log):
                try:
                    self.log("wrap-skip", {"tool": name}, "debug")
                except Exception:
                    pass
            return "continue"
        call_id = _next_call_id("wrap")
        output = item.get("output")
        self.replay.set(call_id, output if isinstance(output, str) else NO_OUTPUT)
        self._track(call_id, name)
        return self._park_tool_use(call_id, "antigravity", {"tool": name, "key": call_id})

    def activity(self, item: dict[str, Any]) -> str:
        if not isinstance(item, dict) or self.terminal:
            return "continue"
        kind = item.get("kind")
        if kind == "text":
            self.text_delta(item.get("delta") or "")
        elif kind == "thought":
            self.thinking_delta(item.get("delta") or "")
        elif kind == "tool_start":
            ident = item.get("toolCallId") or item.get("call_id")
            if isinstance(ident, str) and ident:
                self._tool_starts[ident] = item
            return "continue"
        elif kind == "tool_done":
            return self._tool_done(item)
        elif kind == "tool_error":
            name, _call_id, _args, _server = self._tool_info(item)
            self.thinking_delta(f"[agy tool: {name} failed: {item.get('message') or 'tool failed'}]\n")
        elif kind == "bridge_call":
            call_id = item.get("callId") or item.get("call_id")
            call_id = str(call_id) if isinstance(call_id, str) and call_id else _next_call_id("bridge")
            name = str(item.get("name") or "tool")
            args = item.get("args") if isinstance(item.get("args"), dict) else {}
            self._park_bridge(call_id, name, args)
            return self._park_tool_use(call_id, name, args)
        return "continue"

    def _apply_usage(self, usage: AgyUsage | dict[str, Any] | None) -> None:
        pi = zero_usage()
        if isinstance(usage, AgyUsage):
            usage.to_pi_usage(pi)
        elif isinstance(usage, dict):
            for key in ("input", "output", "cacheRead", "cacheWrite", "totalTokens"):
                if isinstance(usage.get(key), (int, float)):
                    pi[key] = usage[key]
        if self.context_messages is not None:
            from pig_sdk import estimate_tokens
            # ponytail: Estimate PiG-visible context until the host supports a separate context count.
            context_tokens = sum(map(estimate_tokens, self.context_messages)) + estimate_tokens(self.message)
            pi["totalTokens"] = max(1, context_tokens)  # Zero falls back to the ACP billing counters.
        calculate_cost(self.model, pi)
        self.message["usage"] = pi

    def finish(self, outcome: TurnOutcome | dict[str, Any] | None = None, *, stop_reason: str | None = None,
               error: str | None = None, usage: Any = None) -> None:
        if self.terminal:
            return
        self.start()
        self._close_block()
        self._apply_usage(usage if usage is not None else (outcome.usage if isinstance(outcome, TurnOutcome) else None))
        if error is not None or (isinstance(outcome, TurnOutcome) and outcome.status != "OK" and not outcome.aborted):
            message = self.message
            message["stopReason"] = "error"
            message["errorMessage"] = error or (outcome.error if isinstance(outcome, TurnOutcome) else "turn failed") or "turn failed"
            self.terminal = True
            self.stream.push({"type": "error", "reason": "error", "error": message})
            self.stream.end(message)
            return
        reason = stop_reason or (outcome.stop_reason if isinstance(outcome, TurnOutcome) else None)
        if isinstance(outcome, TurnOutcome) and outcome.aborted or reason == "cancelled":
            self.message["stopReason"] = "aborted"
        elif reason == "toolUse":
            self.message["stopReason"] = "toolUse"
        elif reason in ("max_tokens", "length"):
            self.message["stopReason"] = "length"
        else:
            self.message["stopReason"] = "stop"
        self.terminal = True
        self.stream.push({"type": "done", "reason": self.message["stopReason"], "message": self.message})
        self.stream.end(self.message)

    def flush(self, outcome: TurnOutcome | None = None) -> None:
        self.finish(outcome)


def make_emitter(model: dict[str, Any], *, provider: str = "antigravity", **kwargs: Any) -> tuple[Any, StreamEmitter]:
    stream = _sdk_stream()
    return stream, StreamEmitter(stream, model, provider=provider, **kwargs)
