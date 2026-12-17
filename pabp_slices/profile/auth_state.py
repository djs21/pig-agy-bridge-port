"""Content-blind auth metadata detection and auth error classification."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from .paths import gemini_home_dir

AUTH_ERROR_PATTERN = re.compile(
    r"(?:authentication\s+required|not\s+logged\s+in(?:\s+to|to)?\s+antigravity|oauth\s+session\s+expired|"
    r"token\s+(?:has\s+)?(?:expired|revoked|invalid)|invalid\s+token|invalid_grant|\bunauthenticated\b|"
    r"\bHTTP\s*401\b|\bcode[\"\s:]+401\b|error\s+getting\s+token\s+source)", re.IGNORECASE)

AUTH_NOTICE_PATTERN = re.compile(
    r"^\s*(?:⚠\s*)?(?:(?:error)\s*:\s*)?(?:[a-z][a-z-]*\s+)?(?:authentication\s+required|"
    r"not\s+logged\s+in(?:\s+to|to)?\s+antigravity|oauth\s+session\s+expired|"
    r"token\s+(?:has\s+)?(?:expired|revoked|invalid)|invalid_grant|\bunauthenticated\b)", re.IGNORECASE)

AUTH_NOTICE_MAX_CHARS = 400
AUTH_NOTICE_MARKER = re.compile(r"\b(?:agy|antigravity)\b", re.IGNORECASE)


def resolve_antigravity_user_config_dir(platform: str | None = None, home: str | None = None,
                                        env: dict[str, str] | None = None) -> Path:
    import sys
    plat = platform or ("win32" if sys.platform.startswith("win") else "darwin" if sys.platform == "darwin" else "linux")
    e = os.environ if env is None else env
    base = Path(home or e.get("HOME") or os.path.expanduser("~"))
    if plat == "win32":
        appdata = (e.get("APPDATA") or "").strip()
        return Path(appdata) if appdata else base / "AppData" / "Roaming"
    if plat == "darwin":
        return base / "Library" / "Application Support"
    xdg = (e.get("XDG_CONFIG_HOME") or "").strip()
    return Path(xdg) if xdg else base / ".config"


def antigravity_auth_metadata_paths(*, home: str | None = None, env: dict[str, str] | None = None,
                                    platform: str | None = None, profile: str | None = None) -> list[Path]:
    e = os.environ if env is None else env
    base = Path(home or e.get("HOME") or os.path.expanduser("~"))
    gemini = gemini_home_dir(profile, base)
    app_data = gemini / "antigravity-cli"
    user_config = resolve_antigravity_user_config_dir(platform, str(base), e)
    return [
        gemini / "jetski-standalone-oauth-token",
        gemini / "oauth_creds.json",
        gemini / "google_accounts.json",
        app_data / "antigravity-oauth-token",
        user_config / "antigravity" / "credential-user-scope",
    ]


def _metadata_signature(path: Path) -> str:
    try:
        st = path.stat()
        return f"f:{st.st_size}:{st.st_mtime_ns}:{st.st_ino}" if path.is_file() else "nonfile"
    except OSError:
        return "missing"


def has_antigravity_auth_metadata(**kwargs: Any) -> bool:
    return any(_metadata_signature(p) != "missing" for p in antigravity_auth_metadata_paths(**kwargs))


def is_auth_error_message(text: str) -> bool:
    return bool(text) and bool(AUTH_ERROR_PATTERN.search(text))


def detect_auth_notice(response: str) -> bool:
    trimmed = (response or "").strip()
    if not trimmed or len(trimmed) > AUTH_NOTICE_MAX_CHARS:
        return False
    return bool(AUTH_NOTICE_PATTERN.match(trimmed))


def detect_strict_auth_notice(response: str) -> bool:
    return detect_auth_notice(response) and bool(AUTH_NOTICE_MARKER.search(response or ""))


def auth_error_message() -> str:
    return "Antigravity login missing or expired. Run `agy acp --login` in a terminal, then retry this turn."
