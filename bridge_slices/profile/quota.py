"""Subscription quota view via `agy --print /usage --output-format json`."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable

from bridge_slices.models.catalog import spawn_agy_raw

USAGE_TIMEOUT_MS = 30000


def _as_obj(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _first_str(obj: dict[str, Any], keys: list[str]) -> str | None:
    for key in keys:
        value = obj.get(key)
        if isinstance(value, str):
            return value
    return None


def _as_number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _parse_bucket(raw: Any) -> dict[str, Any] | None:
    obj = _as_obj(raw)
    if obj is None:
        return None
    remaining = _as_number(obj.get("remaining_fraction"))
    if remaining is None:
        remaining = _as_number(obj.get("remainingFraction"))
    if remaining is None:
        remaining = _as_number(obj.get("remaining"))
    name = _first_str(obj, ["name", "id"])
    if remaining is None or name is None:
        return None
    bucket: dict[str, Any] = {
        "name": name,
        "window": _first_str(obj, ["window"]) or "unknown",
        "remainingFraction": max(0.0, min(1.0, remaining)),
    }
    bucket_id = _first_str(obj, ["id"])
    if bucket_id is not None:
        bucket["id"] = bucket_id
    reset = _first_str(obj, ["reset_time", "resetTime"])
    if reset is not None:
        bucket["resetTime"] = reset
    return bucket


def _parse_group(raw: Any) -> dict[str, Any] | None:
    obj = _as_obj(raw)
    if obj is None:
        return None
    name = obj.get("name")
    if not isinstance(name, str):
        return None
    raw_buckets = obj.get("buckets")
    buckets = []
    if isinstance(raw_buckets, list):
        for item in raw_buckets:
            parsed = _parse_bucket(item)
            if parsed is not None:
                buckets.append(parsed)
    group: dict[str, Any] = {"name": name, "buckets": buckets}
    desc = obj.get("description")
    if isinstance(desc, str):
        group["description"] = desc
    return group


def parse_agy_usage_json(text: str) -> dict[str, Any]:
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        raise ValueError("response was not JSON")
    if not isinstance(payload, dict):
        raise ValueError("response was not an object")
    inner = _as_obj(payload.get("result")) if "event" in payload else payload
    if inner is None:
        raise ValueError("result envelope carried no result object")
    status = (_first_str(inner, ["status"]) or "").upper()
    if status not in ("", "SUCCESS", "OK"):
        raise ValueError(f"agy reported status {status}")
    command = _as_obj(inner.get("command"))
    if command is None or command.get("name") != "usage":
        raise ValueError("payload is not a /usage command result")
    data = _as_obj(command.get("data")) or _as_obj(inner.get("data"))
    raw_groups = data.get("groups") if data is not None else None
    if not isinstance(raw_groups, list):
        raise ValueError("no quota groups in payload")
    groups = [g for g in (_parse_group(item) for item in raw_groups) if g is not None]
    if not groups:
        raise ValueError("no quota groups returned")
    return {"groups": groups}


def fetch_agy_quota(binary: str, *, timeout_ms: int = USAGE_TIMEOUT_MS,
                    spawner: Callable[[str, list[str], int], str] | None = None) -> dict[str, Any] | None:
    args = ["--print", "/usage", "--output-format", "json",
            "--print-timeout", f"{(timeout_ms + 999) // 1000}s"]
    if spawner is not None:
        raw = spawner(binary, args, timeout_ms + 5000)
    else:
        raw = spawn_agy_raw(binary, args, timeout_ms + 5000)
    if not raw:
        return None
    try:
        return parse_agy_usage_json(raw)
    except ValueError:
        return None


def quota_bar(fraction: float) -> str:
    filled = round(max(0.0, min(1.0, fraction)) * 20)
    return "█" * filled + "░" * (20 - filled)


def reset_label(reset_time: str, now: datetime | None = None) -> str:
    current = now or datetime.now()
    try:
        at = datetime.fromisoformat(reset_time.replace("Z", "+00:00"))
    except ValueError:
        return ""
    local = at.astimezone() if at.tzinfo else at
    same_day = local.date() == current.date()
    label = local.strftime("%H:%M")
    if same_day:
        return f"resets {label}"
    return f"resets {label} on {local.day} {local.strftime('%b')}"


WINDOW_RANK = {"5h": 0, "weekly": 1}


def format_agy_quota_report(report: dict[str, Any], now: datetime | None = None) -> str:
    lines = ["Antigravity quota (account-level, both engines)"]
    for group in report.get("groups", []):
        lines.append("")
        lines.append(group.get("name", ""))
        buckets = sorted(group.get("buckets", []),
                         key=lambda b: WINDOW_RANK.get(b.get("window", ""), 9))
        for bucket in buckets:
            pct = round(float(bucket.get("remainingFraction", 0.0)) * 100)
            reset = ""
            if bucket.get("resetTime"):
                label = reset_label(bucket["resetTime"], now)
                reset = f" · {label}" if label else ""
            lines.append(f"  {bucket.get('name')}: {quota_bar(bucket.get('remainingFraction', 0.0))} {pct}%{reset}")
    return "\n".join(lines)
