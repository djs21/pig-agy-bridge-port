"""Argument parsing for the /agy slash command and /agy-stop."""
from __future__ import annotations

from typing import Any

SUBCOMMANDS = ("status", "help", "doctor", "auth", "clear", "stop", "bridge", "tools", "web", "ask",
               "engine", "change", "profile", "model", "thinking", "timeout", "mode", "digest",
               "handoff", "background", "readonly", "skip-permissions", "lean", "usage", "quota", "artifacts", "tasks")
ALIASES = {"ro": "readonly", "sp": "skip-permissions", "bg": "background", "skip": "skip-permissions",
           "profile": "change", "status": "status", "?": "help", "-h": "help", "--help": "help"}


def parse_command_args(raw: str | None) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        return {"subcommand": "status", "args": [], "rest": ""}
    parts = text.split(None, 1)
    word = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    sub = ALIASES.get(word, word)
    args = rest.split() if rest else []
    return {"subcommand": sub, "args": args, "rest": rest}


def parse_stop_args(raw: str | None) -> dict[str, Any]:
    """`/agy-stop` may carry a prefix argument; stop anything matching it."""
    text = (raw or "").strip()
    return {"prefix": text or None}
