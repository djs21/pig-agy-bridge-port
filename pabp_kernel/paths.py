"""Path resolution for pig-agy-bridge (env-overridable, pure helpers)."""
from __future__ import annotations

import os
import re
from pathlib import Path

PROFILE_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


def home_dir(env: dict[str, str] | None = None) -> Path:
    e = os.environ if env is None else env
    return Path(e.get("HOME") or os.path.expanduser("~"))


def agent_dir(env: dict[str, str] | None = None) -> Path:
    e = os.environ if env is None else env
    override = e.get("PI_CODING_AGENT_DIR")
    if override:
        return Path(override).expanduser()
    return home_dir(e) / ".pi" / "agent"


def bridge_dir(env: dict[str, str] | None = None) -> Path:
    e = os.environ if env is None else env
    override = e.get("AGY_BRIDGE_DIR")
    if override:
        return Path(override).expanduser()
    return agent_dir(e) / "antigravity-bridge"


def config_path(env: dict[str, str] | None = None) -> Path:
    return bridge_dir(env) / "config.json"


def sessions_path(env: dict[str, str] | None = None) -> Path:
    return bridge_dir(env) / "sessions.json"


def extensions_data_dir(env: dict[str, str] | None = None) -> Path:
    e = os.environ if env is None else env
    override = e.get("AGY_EXTENSIONS_DATA_DIR")
    if override:
        return Path(override).expanduser()
    return agent_dir(e).parent / "extensions-data" / "estebanforge" / "pi-antigravity-bridge"


def logs_dir(env: dict[str, str] | None = None) -> Path:
    return extensions_data_dir(env) / "logs"


def models_cache_path(profile: str | None, binary: str, env: dict[str, str] | None = None) -> Path:
    safe_profile = sanitize_profile_name(profile) or "host"
    safe_bin = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(str(binary)).name or "agy")
    return bridge_dir(env) / f"models-cache-{safe_profile}.json"


def temp_root(env: dict[str, str] | None = None) -> Path:
    e = os.environ if env is None else env
    return Path(e.get("AGY_BRIDGE_TMP", "/tmp"))


def state_dir(env: dict[str, str] | None = None) -> Path:
    return bridge_dir(env) / "state"


def staged_agents_dir(env: dict[str, str] | None = None) -> Path:
    return extensions_data_dir(env) / "agents"


def mcp_config_dir(env: dict[str, str] | None = None) -> Path:
    return extensions_data_dir(env) / "mcp"


def sanitize_profile_name(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    name = raw.strip()
    if not name or name in (".", "..") or not PROFILE_NAME_RE.match(name):
        return None
    return name


def profile_container_root(home: Path) -> Path:
    return home / "kontainer-config"


def profile_launcher_bin_dir(home: Path) -> Path:
    return home / "bin"


def _is_modern_agy(entry: Path) -> bool:
    if (entry / ".gemini").is_dir():
        return True
    target = entry.parent.parent / "bin" / entry.name
    try:
        return target.exists() and target.readlink().name == "agy"
    except OSError:
        return False


def profile_container_dir(profile: str, home: Path) -> Path:
    name = sanitize_profile_name(profile)
    if name is None:
        raise ValueError("invalid Antigravity profile name")
    modern = home / ".nlauncher" / "config"
    candidates = [modern / f"agy-{name}"]
    if not name.startswith("agy-"):
        candidates.append(modern / name)
    for entry in candidates:
        if entry.is_dir() and _is_modern_agy(entry):
            return entry
    return profile_container_root(home) / f"agy-{name}"


def profile_gemini_home(profile: str, home: Path) -> Path:
    return profile_container_dir(profile, home) / ".gemini"


def profile_launcher_bin(profile: str, home: Path) -> Path:
    return profile_launcher_bin_dir(home) / profile_container_dir(profile, home).name


def gemini_home_dir(profile: str | None = None, home: Path | None = None) -> Path:
    base = home or home_dir()
    if profile:
        return profile_gemini_home(profile, base)
    return base / ".gemini"


def list_profiles(home: Path | None = None) -> list[str]:
    base = home or home_dir()
    found = set()
    for root, modern in ((base / ".nlauncher" / "config", True), (profile_container_root(base), False)):
        try:
            for entry in root.iterdir():
                if entry.name.startswith("agy-"):
                    name = entry.name[4:]
                elif modern:
                    name = entry.name
                else:
                    continue
                if name in ("off", "default") or sanitize_profile_name(name) != name:
                    continue
                is_agy = _is_modern_agy(entry) if modern else (entry / ".gemini").is_dir()
                if is_agy and entry.is_dir():
                    found.add(name)
        except OSError:
            continue
    return sorted(found)


def agy_brain_root(profile: str | None, home: Path | None = None) -> Path:
    return gemini_home_dir(profile, home) / "antigravity-cli" / "brain"


def agy_conversation_dir(profile: str | None, conversation_id: str, home: Path | None = None) -> Path:
    return agy_brain_root(profile, home) / conversation_id
