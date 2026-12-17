"""Exact ACP turn usage parsing, cost calculation and overflow clamp."""
from __future__ import annotations

from typing import Any

from bridge_slices.engine.types import AgyUsage


def parse_acp_turn_usage(value: Any) -> AgyUsage | None:
    if not isinstance(value, dict) or isinstance(value, list):
        return None

    def count(v: Any) -> int | None:
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            return v
        return None

    input_tokens = count(value.get("inputTokens"))
    output_tokens = count(value.get("outputTokens"))
    total_tokens = count(value.get("totalTokens"))
    if input_tokens is None or output_tokens is None or total_tokens is None:
        return None
    usage = AgyUsage(input_tokens=input_tokens, output_tokens=output_tokens, total_tokens=total_tokens)
    thought = count(value.get("thoughtTokens"))
    if thought is not None:
        usage.thinking_tokens = thought
    cached = count(value.get("cachedReadTokens"))
    if cached is not None:
        usage.cache_read_tokens = cached
    return usage


def parse_agy_usage_dict(value: Any) -> AgyUsage | None:
    if not isinstance(value, dict):
        return None
    def number(key: str) -> int | None:
        v = value.get(key)
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None
    fields = {
        "input_tokens": number("input_tokens"),
        "output_tokens": number("output_tokens"),
        "thinking_tokens": number("thinking_tokens"),
        "cache_read_tokens": number("cache_read_tokens"),
        "total_tokens": number("total_tokens"),
    }
    if all(v is None for v in fields.values()):
        return None
    return AgyUsage(**fields)


def calculate_cost(model: dict[str, Any], usage: dict[str, Any]) -> dict[str, Any]:
    cost_spec = model.get("cost") if isinstance(model.get("cost"), dict) else {}
    def price(key: str) -> float:
        value = cost_spec.get(key, 0)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0
    cost = usage.setdefault("cost", {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0})
    cost["input"] = float(usage.get("input", 0)) * price("input") / 1_000_000
    cost["output"] = float(usage.get("output", 0)) * price("output") / 1_000_000
    cost["cacheRead"] = float(usage.get("cacheRead", 0)) * price("cacheRead") / 1_000_000
    cost["cacheWrite"] = float(usage.get("cacheWrite", 0)) * price("cacheWrite") / 1_000_000
    cost["total"] = cost["input"] + cost["output"] + cost["cacheRead"] + cost["cacheWrite"]
    return usage


def clamp_overflow_usage(usage: dict[str, Any], context_window: int | None) -> dict[str, Any]:
    if not context_window or context_window <= 0:
        return usage
    total = usage.get("totalTokens", 0)
    if not isinstance(total, (int, float)) or total <= 0 or total > context_window:
        return usage
    raw_input = usage.get("input", 0) + usage.get("cacheRead", 0)
    if raw_input <= context_window:
        return usage
    output = usage.get("output", 0)
    target = total - output if isinstance(output, (int, float)) and 0 <= output < total else total
    scaled_input = min(target, max(0, round(usage.get("input", 0) / raw_input * target)))
    usage["input"] = scaled_input
    usage["cacheRead"] = target - scaled_input
    return usage


def merge_usage(total: dict[str, Any], part: dict[str, Any]) -> dict[str, Any]:
    for key in ("input", "output", "cacheRead", "cacheWrite", "totalTokens"):
        total[key] = total.get(key, 0) + part.get(key, 0)
    return total
