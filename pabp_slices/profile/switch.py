"""Atomic profile switching and post-catalog model fallback."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from pabp_kernel.config.load import load_config, save_config
from pabp_kernel.config.models import Config

from .paths import sanitize_profile_name


@dataclass
class SwitchResult:
    ok: bool
    profile: str | None = None
    entries: list[Any] = field(default_factory=list)
    model_id: str | None = None
    model_changed: bool = False
    error: str | None = None


def pick_model_id(entries: Iterable[Any], current_id: str | None, default_model: str) -> tuple[str | None, bool]:
    """Keep current when still offered; else default bridge model; else first."""
    ids: list[str] = []
    for entry in entries:
        value = entry.id if hasattr(entry, "id") else (entry.get("id") if isinstance(entry, dict) else str(entry))
        if value:
            ids.append(value)
    if current_id and current_id in ids:
        return current_id, False
    if default_model in ids:
        return default_model, bool(current_id and current_id != default_model)
    if ids:
        return ids[0], bool(current_id and current_id != ids[0])
    return current_id, False


def switch_profile(new_profile: str | None, *, config_path: str | Path | None = None,
                   env: dict[str, str] | None = None,
                   recycle_backend: Callable[[str | None], None] | None = None,
                   refresh_catalog: Callable[[str | None], list[Any]] | None = None,
                   current_model_id: str | None = None) -> SwitchResult:
    """Validate, persist, recycle and refresh catalog.

    Validation happens before any side effect so a failed switch never
    corrupts the active profile.
    """
    if new_profile is not None:
        cleaned = new_profile.strip() if isinstance(new_profile, str) else None
        if cleaned in (None, "", "off"):
            target = None
        else:
            target = sanitize_profile_name(cleaned)
            if target is None:
                return SwitchResult(ok=False, error=f"invalid profile name: {new_profile}")
    else:
        target = None
    if "AGY_PROFILE" in (os.environ if env is None else env):
        return SwitchResult(ok=False, error="AGY_PROFILE overrides the saved profile; unset it to switch")
    previous = load_config(config_path, env=env)
    try:
        saved = save_config({"profile": target}, config_path, env=env)
    except OSError as exc:
        return SwitchResult(ok=False, error=f"cannot save config: {exc}")
    try:
        if recycle_backend is not None:
            recycle_backend(saved.profile)
    except Exception as exc:
        try:
            save_config({"profile": previous.profile}, config_path, env=env)
        except OSError:
            pass
        return SwitchResult(ok=False, error=f"recycle failed: {exc}")
    entries: list[Any] = []
    if refresh_catalog is not None:
        try:
            entries = list(refresh_catalog(saved.profile) or [])
        except Exception as exc:
            entries = []
            saved = load_config(config_path, env=env)
            return SwitchResult(ok=True, profile=saved.profile, entries=[], error=f"catalog refresh failed: {exc}")
    model_id, changed = pick_model_id(entries, current_model_id, saved.default_model)
    return SwitchResult(ok=True, profile=saved.profile, entries=entries,
                        model_id=model_id, model_changed=changed)


def apply_catalog_model(entries: Iterable[Any], current_id: str | None, default_model: str,
                        apply_model: Callable[[str], None] | None = None,
                        notify: Callable[[str], None] | None = None) -> tuple[str | None, bool]:
    model_id, changed = pick_model_id(entries, current_id, default_model)
    if changed and model_id:
        if apply_model is not None:
            apply_model(model_id)
        if notify is not None:
            notify(f"model {current_id} not offered by the new profile; switched to {model_id}")
    return model_id, changed
