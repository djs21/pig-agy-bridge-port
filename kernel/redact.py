"""Secret redaction for logs, stderr tails and error messages."""
from __future__ import annotations

import re

SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:AIza|sk-|npm_|gh[opurs]_)[A-Za-z0-9_-]{12,}"), "<redacted>"),
    (re.compile(r"\b(?:ya29\.|1//)[A-Za-z0-9._~+/-]{12,}"), "<redacted>"),
    (re.compile(r"\b4/0A[A-Za-z0-9_-]{10,}"), "<redacted>"),
    (re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{10,}"), "<redacted>"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,256}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "<redacted>"),
    (re.compile(r"\b(https?://)[^/?#\s]*@", re.IGNORECASE), r"\1<redacted>@"),
    (re.compile(r"((?:authorization|cookie|set-cookie)\s*[:=]\s*)[^\r\n]+", re.IGNORECASE), r"\1<redacted>"),
    (re.compile(r"\b(Bearer\s+)(?=[A-Za-z0-9._~+/-]*\d|[A-Za-z0-9._~+/-]{24})[A-Za-z0-9._~+/-]{8,}", re.IGNORECASE), r"\1<redacted>"),
    (re.compile(
        r"((?:[\"']?(?:access_token|refresh_token|id_token|client_secret|api[-_]?key|passw(?:or)?d|authorization)[\"']?)\s*[:=]\s*[\"']?)[^\"'\s,;&}]+",
        re.IGNORECASE), r"\1<redacted>"),
]

SECRET_KEY_RE = re.compile(r"token|secret|password|passphrase|authorization|api[-_]?key|cookie|headers", re.IGNORECASE)


def redact_text(text: str) -> str:
    out = str(text)
    for pattern, replacement in SECRET_PATTERNS:
        out = pattern.sub(replacement, out)
    return out
