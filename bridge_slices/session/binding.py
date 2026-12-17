"""Session binding keys scoped by engine, lean mode and container profile."""
from __future__ import annotations

from typing import Any, Callable

from bridge_slices.profile.paths import active_profile


def session_key(options: Any, cwd: str, engine: str = "stream-json", lean: bool = False,
                profile: str | None = None, env: dict[str, str] | None = None) -> str:
    sid = None
    if isinstance(options, dict):
        sid = options.get("sessionId") or options.get("session_id")
    elif options is not None:
        sid = getattr(options, "session_id", None) or getattr(options, "sessionId", None)
    base = f"sid:{sid}" if isinstance(sid, str) and sid else f"cwd:{cwd}"
    if profile is None:
        profile = active_profile(env=env)
    key = base
    if engine == "acp":
        key += "@acp"
    if lean:
        key += "@lean"
    if profile:
        key += f"@profile:{profile}"
    return key


def rotate_session_on_compaction(store: Any, key: str,
                                 pending_compaction_handoff: set[str] | None = None) -> str | None:
    existing = store.get(key)
    if existing is None:
        return None
    conversation_id = existing.get("conversationId") if isinstance(existing, dict) else getattr(existing, "conversation_id", None)
    store.delete(key)
    if pending_compaction_handoff is not None:
        pending_compaction_handoff.add(key)
    return conversation_id
