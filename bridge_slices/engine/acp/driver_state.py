"""Per-turn state and mode mapping shared by ACP driver modules."""
from __future__ import annotations

import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any

from bridge_slices.engine.acp.events import TextAccumulator
from bridge_slices.engine.types import TurnOutcome, TurnRequest


def acp_mode(mode: str, skip_permissions: bool) -> str:
    if skip_permissions:
        return "accept-edits"
    if mode == "plan":
        return "plan"
    if mode == "accept-edits":
        return "accept-edits"
    return "default"


@dataclass
class ActiveTurn:
    request: TurnRequest
    request_id: str
    activity_queue: list[dict[str, Any]] = field(default_factory=list)
    cond: threading.Condition = field(default_factory=threading.Condition)
    future: Future = field(default_factory=Future)
    closed: bool = False
    session_id: str | None = None
    response: TextAccumulator = field(default_factory=TextAccumulator)
    outcome: TurnOutcome = field(default_factory=TurnOutcome)
    prompt_started: bool = False
    aborted: bool = False
    aborted_by: str | None = None
    parks: int = 0
    deadline: float | None = None
    remaining_ms: float | None = None
    overall_timer: threading.Timer | None = None
    idle_timer: threading.Timer | None = None
    usage: dict[str, int] | None = None
    tool_calls: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_tool_error: dict[str, str] | None = None
    park_started: float | None = None
    timer_lock: threading.Lock = field(default_factory=threading.Lock)
