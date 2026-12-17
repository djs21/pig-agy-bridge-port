"""Shared stdout framing defense for both engines."""
from __future__ import annotations

MAX_FRAME_BYTES = 32 * 1024 * 1024
NOISE_MARKERS = ("Opening in existing browser session.",)


def is_known_noise_line(line: str) -> bool:
    trimmed = (line or "").strip()
    if not trimmed:
        return False
    return any(trimmed == marker for marker in NOISE_MARKERS)


def strip_glued_noise(line: str) -> str | None:
    for marker in NOISE_MARKERS:
        index = line.find(marker)
        if index >= 0:
            return line[index + len(marker):].strip()
    return None
