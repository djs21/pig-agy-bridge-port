"""Client-side usage synthesis fallback for ACP turns without real usage."""
from __future__ import annotations

import re
from typing import Any

from bridge_slices.engine.types import AgyUsage

TOKEN_RE = re.compile(r"\w+|[^\s\w]")


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return len(TOKEN_RE.findall(text))


def synthesize_usage(*, mode: str = "estimate", prompt: str = "", input_tokens: int | None = None,
                     context_text: str = "", text_tokens: int = 0, thought_tokens: int = 0,
                     text_deltas: int = 0, thought_deltas: int = 0) -> AgyUsage | None:
    if mode == "off":
        return None
    if input_tokens is None:
        combined = f"{prompt}\n{context_text}" if context_text else prompt
        input_tokens = estimate_tokens(combined)
    if mode == "direct":
        thought = thought_deltas
        text = text_deltas
    else:
        thought = thought_tokens
        text = text_tokens
    output = text + thought
    if input_tokens == 0 and output == 0:
        return None
    return AgyUsage(input_tokens=input_tokens, output_tokens=output,
                    thinking_tokens=thought, total_tokens=input_tokens + output)


class UsageEstimator:
    """Aggregate per-turn estimates; never overrides exact server usage."""

    def __init__(self, mode: str = "estimate") -> None:
        self.mode = mode
        self.exact_seen = False
        self.turns: list[AgyUsage] = []

    def estimate(self, **kwargs: Any) -> AgyUsage | None:
        if self.exact_seen:
            return None
        return synthesize_usage(mode=self.mode, **kwargs)

    def record_exact(self, usage: AgyUsage | None) -> AgyUsage | None:
        if usage is not None:
            self.exact_seen = True
            self.turns.append(usage)
        return usage

    def record_estimated(self, usage: AgyUsage | None) -> AgyUsage | None:
        if usage is not None and not self.exact_seen:
            self.turns.append(usage)
        return usage

    def aggregate(self) -> dict[str, int]:
        totals = {"input": 0, "output": 0, "cacheRead": 0, "totalTokens": 0}
        for usage in self.turns:
            pi = usage.to_pi_usage()
            totals["input"] += pi["input"]
            totals["output"] += pi["output"]
            totals["cacheRead"] += pi["cacheRead"]
            totals["totalTokens"] += pi["totalTokens"]
        return totals
