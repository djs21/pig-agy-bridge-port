"""Stateful suppression of <SYSTEM_MESSAGE> blocks in streamed text."""
from __future__ import annotations

import re

START_MARKER = "The following is a <SYSTEM_MESSAGE>"
END_MARKER = "</SYSTEM_MESSAGE>"
SYSTEM_MESSAGE_RE = re.compile(
    r"(?:\r?\n)?The following is a <SYSTEM_MESSAGE>[\s\S]*?</SYSTEM_MESSAGE>(?:\r?\n)?"
)


def sanitize_system_message(text: str) -> str:
    return SYSTEM_MESSAGE_RE.sub("", text or "")


class StreamSanitizer:
    def __init__(self) -> None:
        self._buffer = ""
        self._suppressing = False
        self._suppressed_acc = ""
        self._emitted_any = False

    def push(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buffer += chunk
        out = ""
        while self._buffer:
            if not self._suppressing:
                idx = self._buffer.find(START_MARKER)
                if idx != -1:
                    if idx > 0:
                        before = self._buffer[:idx]
                        if not (not self._emitted_any and before.strip() == ""):
                            trimmed = re.sub(r"\r?\n$", "", before)
                            if trimmed:
                                out += trimmed
                                self._emitted_any = True
                    self._buffer = self._buffer[idx + len(START_MARKER):]
                    self._suppressing = True
                    self._suppressed_acc = START_MARKER
                    continue
                overlap = self._overlap(START_MARKER)
                if overlap:
                    safe = len(self._buffer) - overlap
                    if safe > 0:
                        out += self._buffer[:safe]
                        self._emitted_any = True
                        self._buffer = self._buffer[safe:]
                    break
                out += self._buffer
                self._emitted_any = True
                self._buffer = ""
                break
            idx = self._buffer.find(END_MARKER)
            if idx != -1:
                after = idx + len(END_MARKER)
                if not self._emitted_any:
                    while after < len(self._buffer) and self._buffer[after] in "\r\n":
                        after += 1
                else:
                    for token in ("\r\n\r\n", "\n\n", "\r\n", "\n"):
                        if self._buffer.startswith(token, after):
                            after += len(token)
                            break
                self._buffer = self._buffer[after:]
                self._suppressing = False
                self._suppressed_acc = ""
                continue
            overlap = self._overlap(END_MARKER)
            if overlap:
                self._suppressed_acc += self._buffer[:-overlap]
                self._buffer = self._buffer[-overlap:]
            else:
                self._suppressed_acc += self._buffer
                self._buffer = ""
            break
        return out

    def _overlap(self, marker: str) -> int:
        maximum = min(len(self._buffer), len(marker) - 1)
        for length in range(maximum, 0, -1):
            if marker.startswith(self._buffer[-length:]):
                return length
        return 0

    def flush(self) -> str:
        if self._suppressing:
            unclosed = self._suppressed_acc + self._buffer
            self._buffer = ""
            self._suppressed_acc = ""
            self._suppressing = False
            if unclosed:
                self._emitted_any = True
            return unclosed
        remaining = self._buffer
        self._buffer = ""
        if remaining:
            self._emitted_any = True
        return remaining

    def peek(self) -> str:
        return "" if self._suppressing else self._buffer

    def reset(self) -> None:
        self._buffer = ""
        self._suppressed_acc = ""
        self._suppressing = False
        self._emitted_any = False
