"""Shared offline fixtures/fakes for pig-agy-bridge tests."""
from __future__ import annotations

import glob
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
try:
    import pig_sdk  # noqa: F401
except Exception:
    for candidate in glob.glob(os.path.expanduser("~/.pig/state/pigsdk/sdk-py-*")):
        if candidate not in sys.path:
            sys.path.insert(0, candidate)

FIXTURES = ROOT / "fixtures"


class FakeSM:
    def __init__(self, entries=None, cwd="/workspace", session_id="sess-1"):
        self._entries = list(entries or [])
        self._cwd = cwd
        self._session_id = session_id

    def get_cwd(self):
        return self._cwd

    def get_entries(self):
        return list(self._entries)

    def get_branch(self):
        return list(self._entries)

    def get_session_id(self):
        return self._session_id

    def get_session_file(self):
        return None


class FakeUI:
    def __init__(self, select_answer=0, confirm_answer=True):
        self.notifications = []
        self.statuses = {}
        self.select_answer = select_answer
        self.confirm_answer = confirm_answer
        self.selected = []
        self.confirmed = []

    def notify(self, message, level="info"):
        self.notifications.append((level, message))

    def set_status(self, key, text):
        self.statuses[key] = text

    def clear_status(self, key):
        self.statuses.pop(key, None)


class FakeCtx:
    def __init__(self, entries=None, *, ui=True, cwd="/workspace", session_id="sess-1",
                 model=None, model_registry=None):
        self.entries = list(entries or [])
        self.ui_enabled = ui
        self.fake_ui = FakeUI()
        self.cwd = cwd
        self.session_id = session_id
        self.model = model or {"provider": "antigravity", "id": "gemini-3-6-flash-medium", "api": "agy-bridge"}
        self.model_registry = model_registry
        self.appended = []
        self.sent_messages = []
        self.session_manager = FakeSM(self.entries, cwd, session_id)
        self.aborted = False
        self.cancelled = False

    def has_ui(self):
        return self.ui_enabled

    def notify(self, message, level="info"):
        self.fake_ui.notify(message, level)

    def set_status(self, key, text):
        self.fake_ui.set_status(key, text)

    def clear_status(self, key):
        self.fake_ui.clear_status(key)

    def select(self, title, options):
        self.fake_ui.selected.append((title, list(options)))
        if self.fake_ui.select_answer is None:
            return None
        return options[self.fake_ui.select_answer] if options else None

    def confirm(self, title, message):
        self.fake_ui.confirmed.append((title, message))
        return self.fake_ui.confirm_answer

    def get_entries(self):
        return list(self.entries)

    def get_branch(self):
        return list(self.entries)

    def get_session_id(self):
        return self.session_id

    def get_cwd(self):
        return self.cwd

    def append_entry(self, custom_type, data):
        entry = {"type": "custom", "customType": custom_type, "data": data}
        self.appended.append((custom_type, data))
        self.entries.append(entry)
        return entry

    def send_message(self, custom_type, content, display=True, trigger_turn=False, deliver_as=None):
        self.sent_messages.append({"custom_type": custom_type, "content": content,
                                   "trigger_turn": trigger_turn, "deliver_as": deliver_as})

    def send_user_message(self, prompt, **kwargs):
        self.sent_messages.append({"user": prompt, "trigger_turn": True})

    def is_idle(self):
        return True

    def is_cancelled(self):
        return self.cancelled

    def abort(self):
        self.aborted = True
        return True

    def on_update(self, cb):
        return lambda: None

    def get_all_tools(self):
        return []

    def get_active_tools(self):
        return []

    def get_commands(self):
        return []


class FakeExt:
    def __init__(self, name="pig-agy-bridge"):
        self.name = name
        self.handlers = {}
        self.tools = []
        self.commands = {}
        self.providers = []

    def on_event(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)
        return lambda: None

    def tool(self, name, description, schema, handler):
        self.tools.append({"name": name, "description": description, "schema": schema, "handler": handler})

    def command(self, name, description, handler, **kwargs):
        self.commands[name] = handler

    def register_provider(self, name, config=None):
        self.providers.append((name, config))
        if isinstance(name, str) and isinstance(config, dict):
            cb = config.get("streamSimple")
            if callable(cb):
                self.handlers.setdefault("__stream_simple__", []).append(cb)


def fixture(*parts: str) -> Path:
    return FIXTURES.joinpath(*parts)


def fixture_json(*parts: str) -> Any:
    return json.loads(fixture(*parts).read_text(encoding="utf-8"))


def temp_home() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="pagb-test-")


def isolated_env(home: str, **extra: str) -> dict[str, str]:
    env = {"HOME": home, "PATH": os.environ.get("PATH", "")}
    env.update(extra)
    return env
