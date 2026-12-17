"""Per-profile atomic model catalog cache with TTL and background refresh."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable

from bridge_kernel.io import atomic_write_json, read_json
from bridge_kernel import paths

from .catalog import FALLBACK_MODELS, ModelEntry, entries_from_raw, spawn_agy_models_raw

MODELS_CACHE_TTL_MS = 5 * 60_000


def cache_key(binary: str, profile: str | None) -> str:
    return f"{profile or ''}|{binary}"


def read_models_cache(cache_path: str | Path, key: str | None = None) -> dict[str, Any] | None:
    parsed = read_json(cache_path, default=None)
    if not isinstance(parsed, dict):
        return None
    raw = parsed.get("raw")
    saved_at = parsed.get("savedAt")
    if not isinstance(raw, str) or not isinstance(saved_at, (int, float)) or isinstance(saved_at, bool):
        return None
    if key is not None and parsed.get("key") != key:
        return None
    return parsed


def write_models_cache(raw: str, cache_path: str | Path, key: str | None = None) -> bool:
    entry: dict[str, Any] = {"raw": raw, "savedAt": int(time.time() * 1000)}
    if key is not None:
        entry["key"] = key
    try:
        atomic_write_json(cache_path, entry, mode=0o600)
        return True
    except OSError:
        return False


def refresh_models_in_background(binary: str, cache_path: str | Path, key: str,
                                 spawner: Callable[[str], str] = spawn_agy_models_raw,
                                 daemon: bool = True) -> threading.Thread:
    def run() -> None:
        try:
            raw = spawner(binary)
            if raw:
                write_models_cache(raw, cache_path, key)
        except Exception:
            return
    thread = threading.Thread(target=run, daemon=daemon)
    thread.start()
    return thread


def load_model_catalog_raw(binary: str, cache_path: str | Path | None = None,
                           key: str | None = None, *, profile: str | None = None,
                           ttl_ms: int = MODELS_CACHE_TTL_MS,
                           now_ms: int | None = None,
                           spawner: Callable[[str], str] = spawn_agy_models_raw,
                           background: bool = True) -> str:
    path = Path(cache_path) if cache_path is not None else paths.models_cache_path(profile, binary)
    cache_key_value = key if key is not None else cache_key(binary, profile)
    cache = read_models_cache(path, cache_key_value)
    current = int(time.time() * 1000) if now_ms is None else now_ms
    if cache is not None:
        if current - int(cache["savedAt"]) < ttl_ms:
            return cache["raw"]
        if background:
            refresh_models_in_background(binary, path, cache_key_value, spawner)
        return cache["raw"]
    raw = spawner(binary)
    if raw:
        write_models_cache(raw, path, cache_key_value)
    return raw


def catalog_entries(binary: str, profile: str | None = None, **kwargs: Any) -> tuple[list[ModelEntry], bool]:
    """Return (entries, using_fallback) using cache then fallback list."""
    raw = load_model_catalog_raw(binary, profile=profile, **kwargs)
    entries = entries_from_raw(raw)
    if entries:
        return entries, False
    return [ModelEntry(e.full, e.id, list(e.efforts)) for e in FALLBACK_MODELS], True
