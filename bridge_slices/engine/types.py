"""Turn driver contracts shared by ACP and stream-json engines."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class AgyUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    cache_read_tokens: int | None = None
    total_tokens: int | None = None

    def to_pi_usage(self, target: dict[str, Any] | None = None) -> dict[str, Any]:
        usage = target if target is not None else {
            "input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0,
            "totalTokens": 0, "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0},
        }
        if self.input_tokens is not None:
            usage["input"] = self.input_tokens
        if self.output_tokens is not None:
            usage["output"] = self.output_tokens
        if self.cache_read_tokens is not None:
            usage["cacheRead"] = self.cache_read_tokens
        if self.total_tokens is not None:
            usage["totalTokens"] = self.total_tokens
        elif self.input_tokens is not None or self.output_tokens is not None:
            usage["totalTokens"] = int(usage["input"]) + int(usage["output"])
        return usage


def zero_usage() -> dict[str, Any]:
    return {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0,
            "totalTokens": 0, "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0}}


@dataclass
class TurnRequest:
    cwd: str
    model: str
    mode: str = "accept-edits"
    skip_permissions: bool = True
    timeout_min: int = 0
    inactivity_min: int = 5
    conversation_id: str | None = None
    prompt: str = ""
    effort: str | None = None
    images: list[dict[str, str]] = field(default_factory=list)
    agent: str | None = None
    context_block: dict[str, str] | None = None
    signal: Any = None


@dataclass
class TurnOutcome:
    status: str = "OK"
    response: str = ""
    error: str | None = None
    conversation_id: str | None = None
    usage: AgyUsage | None = None
    model_output_seen: bool = False
    saw_result: bool = False
    aborted: bool = False
    deadline: str | None = None
    stop_reason: str | None = None


@dataclass
class DriverSnapshot:
    conversation_id: str | None = None
    alive: bool = True
    lifecycle: list[dict[str, Any]] = field(default_factory=list)
    server_version: str | None = None


class TurnHandle:
    def __init__(self, outcome_future: Any, activities: Any, cancel: Callable[[], None] | None = None) -> None:
        self.outcome = outcome_future
        self.activities = activities
        self._cancel = cancel

    def cancel(self) -> None:
        if self._cancel is not None:
            self._cancel()


def make_activity(kind: str, **fields: Any) -> dict[str, Any]:
    return {"kind": kind, **fields}
