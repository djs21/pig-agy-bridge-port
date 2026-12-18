"""pi-ai assistant message event stream adapter shared by stream_simple."""
from __future__ import annotations

import time
from typing import Any

from pabp_slices.engine.types import AgyUsage, TurnOutcome, zero_usage
from pabp_slices.engine.acp.usage import calculate_cost

_EMPTY_USAGE = zero_usage


def _sdk_stream():
    import pig_sdk
    return pig_sdk.create_assistant_message_event_stream()


class StreamEmitter:
    """Builds the assistant message and pushes pi-ai wire events in order."""

    def __init__(self, stream: Any, model: dict[str, Any], *, provider: str = "antigravity") -> None:
        self.stream = stream
        self.model = model
        self.message: dict[str, Any] = {
            "role": "assistant", "content": [], "api": model.get("api", "agy-bridge"),
            "provider": model.get("provider") or provider, "model": model.get("id", ""),
            "usage": _EMPTY_USAGE(), "stopReason": "stop", "timestamp": int(time.time() * 1000),
        }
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

    def activity(self, item: dict[str, Any]) -> None:
        kind = item.get("kind")
        if kind == "text":
            self.text_delta(item.get("delta") or "")
        elif kind == "thought":
            self.thinking_delta(item.get("delta") or "")
        elif kind == "tool_start":
            call = {"id": item.get("toolCallId") or "", "name": item.get("name") or "tool",
                    "arguments": item.get("args") if isinstance(item.get("args"), dict) else {}}
            self.tool_use(call["id"], call["name"], call["arguments"])

    def _apply_usage(self, usage: AgyUsage | dict[str, Any] | None) -> None:
        if usage is None:
            return
        if isinstance(usage, AgyUsage):
            pi = usage.to_pi_usage(zero_usage())
        else:
            pi = zero_usage()
            for key in ("input", "output", "cacheRead", "cacheWrite", "totalTokens"):
                if isinstance(usage.get(key), (int, float)):
                    pi[key] = usage[key]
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


def make_emitter(model: dict[str, Any], *, provider: str = "antigravity") -> tuple[Any, StreamEmitter]:
    stream = _sdk_stream()
    return stream, StreamEmitter(stream, model, provider=provider)
