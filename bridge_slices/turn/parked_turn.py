"""Stall probe extracting a withheld final answer from an agy transcript."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PARKED_PROBE_MAX_BYTES = 512 * 1024
CREATED_AT_TOLERANCE_MS = 2_000


def _parse_ts(value: str) -> float | None:
    try:
        text = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp() * 1000.0
    except (ValueError, AttributeError):
        return None


def extract_parked_answer(tail: str, turn_started_ms: float) -> str | None:
    lines = (tail or "").split("\n")
    for raw in reversed(lines):
        line = raw.strip()
        if not line:
            continue
        try:
            step = json.loads(line)
        except ValueError:
            continue
        if not isinstance(step, dict):
            continue
        created = step.get("created_at")
        if not isinstance(created, str):
            continue
        created_ms = _parse_ts(created)
        if created_ms is None:
            continue
        if created_ms < turn_started_ms - CREATED_AT_TOLERANCE_MS:
            break
        if step.get("source") != "MODEL" or step.get("status") != "DONE":
            return None
        if step.get("type") != "PLANNER_RESPONSE":
            return None
        tool_calls = step.get("tool_calls")
        if isinstance(tool_calls, list) and len(tool_calls) > 0:
            return None
        content = step.get("content")
        if not isinstance(content, str) or not content:
            return None
        return content
    return None


def read_transcript_tail(file_path: str | Path, max_bytes: int = PARKED_PROBE_MAX_BYTES) -> str:
    try:
        with open(file_path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            start = max(0, size - max_bytes)
            handle.seek(start)
            return handle.read(max_bytes).decode("utf-8", errors="replace")
    except OSError:
        return ""


def parked_turn_answer(conversation_id: str, turn_started_ms: float,
                       home: str | None = None) -> str | None:
    from bridge_kernel.paths import agy_conversation_dir
    transcript = Path(agy_conversation_dir("stream-json", conversation_id, Path(home) if home else None)) / ".system_generated" / "logs" / "transcript_full.jsonl"
    tail = read_transcript_tail(transcript)
    if not tail:
        return None
    return extract_parked_answer(tail, turn_started_ms)
