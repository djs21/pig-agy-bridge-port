"""Per-extension runtime state and compatibility helpers."""
from __future__ import annotations

import threading
import time
from typing import Any

from .config.load import load_config
from .logging import DailyLogger


class Runtime:
    """Mutable state owned by one extension instance (no module globals)."""

    def __init__(self, ext: Any) -> None:
        self.ext = ext
        self.config = None
        self.log: DailyLogger | None = None
        self.shutdown = threading.Event()
        self.started_at = time.time()
        self.session_id: str | None = None
        self.cwd: str | None = None
        self.stores: dict[str, Any] = {}
        self.engines: dict[str, Any] = {}
        self.drivers: dict[str, Any] = {}
        self.round_trips: Any = None
        self.replay: Any = None
        self.active_channels: list[Any] = []
        self.parked_turns: dict[str, Any] = {}
        self.server_handle: Any = None
        self.hidden_tools: set[str] = set()
        self.config_warnings: list[str] = []
        self.agy_bin: str | None = None
        self.catalog: list[dict] = []
        self.provider_id: str | None = None
        self.model_entries: list[Any] = []
        self.ctx: Any = None
        self.tools: dict[str, Any] = {}

    def load_config(self, config_file: str | None = None, **kwargs: Any):
        cfg = load_config(config_file, **kwargs)
        self.config = cfg
        self.config_warnings = list(cfg.parse_warnings)
        if self.log is None:
            from . import paths
            self.log = DailyLogger(paths.logs_dir())
        return cfg

    def ensure_config(self, **kwargs: Any):
        if self.config is None:
            return self.load_config(**kwargs)
        return self.config

    def recycle_backend(self, profile: str | None) -> None:
        if self.active_channels or self.parked_turns:
            raise RuntimeError("finish or stop the current Antigravity turn before switching profiles")
        from pabp_slices.profile.paths import resolve_agy_binary

        binary = resolve_agy_binary(profile)
        for driver in self.drivers.values():
            driver.close()
        self.drivers.clear()
        if self.config is not None:
            self.config.profile = profile
        self.agy_bin = binary

    def debug(self, event: str, data: Any = None, level: str = "info") -> None:
        if self.log is not None:
            self.log.log(event, data, level)

    def is_shutdown(self) -> bool:
        return self.shutdown.is_set()


def safe_has_ui(ctx: Any) -> bool:
    try:
        return bool(ctx.has_ui())
    except Exception:
        return False


def notify(ctx: Any, message: str, level: str = "info") -> None:
    if not safe_has_ui(ctx):
        return
    try:
        ctx.notify(message, level)
    except Exception:
        pass


def set_status(ctx: Any, key: str, text: str | None) -> None:
    try:
        if text is None:
            ctx.clear_status(key)
        else:
            ctx.set_status(key, text)
    except Exception:
        pass


def get_session_id(ctx: Any) -> str | None:
    try:
        manager = ctx.session_manager
        getter = getattr(manager, "get_session_id", None)
        if callable(getter):
            value = getter()
            if isinstance(value, str):
                return value
        value = ctx.get_session_id()
        return value if isinstance(value, str) else None
    except Exception:
        return None


def get_cwd(ctx: Any) -> str | None:
    try:
        value = ctx.cwd
        if isinstance(value, str):
            return value
    except Exception:
        pass
    try:
        value = ctx.session_manager.get_cwd()
        return value if isinstance(value, str) else None
    except Exception:
        return None


def get_entries(ctx: Any) -> list[Any]:
    try:
        entries = ctx.get_entries()
        return list(entries) if entries else []
    except Exception:
        return []


def get_branch(ctx: Any) -> list[Any]:
    try:
        branch = ctx.get_branch()
        return list(branch) if branch else []
    except Exception:
        return get_entries(ctx)
