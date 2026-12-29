"""nlauncher profile resolution: active profile, paths, binary and spawn target."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pabp_kernel import paths as kpaths
from pabp_kernel.config.load import load_config
from pabp_kernel.config.models import Config


def sanitize_profile_name(raw: Any) -> str | None:
    return kpaths.sanitize_profile_name(raw)


def active_profile(config: Config | None = None, env: dict[str, str] | None = None) -> str | None:
    e = os.environ if env is None else env
    if "AGY_PROFILE" in e:
        return sanitize_profile_name(e.get("AGY_PROFILE"))
    cfg = config if config is not None else load_config(env=e)
    return sanitize_profile_name(getattr(cfg, "profile", None))


def profile_container_root(home: Path | None = None) -> Path:
    return kpaths.profile_container_root(home or kpaths.home_dir())


def profile_container_dir(profile: str, home: Path | None = None) -> Path:
    return kpaths.profile_container_dir(profile, home or kpaths.home_dir())


def profile_gemini_home(profile: str, home: Path | None = None) -> Path:
    return kpaths.profile_gemini_home(profile, home or kpaths.home_dir())


def profile_launcher_bin(profile: str, home: Path | None = None) -> Path:
    return kpaths.profile_launcher_bin(profile, home or kpaths.home_dir())


def list_agy_profiles(home: Path | None = None) -> list[str]:
    return kpaths.list_profiles(home)


def gemini_home_dir(profile: str | None = None, home: Path | None = None) -> Path:
    if profile is None:
        profile = active_profile()
    return kpaths.gemini_home_dir(profile, home)


def resolve_agy_binary(profile: str | None = None, home: Path | None = None,
                       env: dict[str, str] | None = None) -> str:
    e = os.environ if env is None else env
    if profile is None:
        profile = active_profile(env=e)
    if profile:
        # Keep the launcher name: the raw binary does not set the container HOME.
        return str(profile_launcher_bin(profile, home or kpaths.home_dir(e)))
    return e.get("AGY_BIN") or "agy"


def agy_brain_root(profile: str | None = None, home: Path | None = None) -> Path:
    return kpaths.agy_brain_root(profile, home)


def agy_conversation_dir(conversation_id: str, profile: str | None = None,
                         home: Path | None = None) -> Path:
    return kpaths.agy_conversation_dir(profile, conversation_id, home)


@dataclass
class SpawnTarget:
    profile: str | None
    binary: str
    home: Path
    gemini_home: Path
    env: dict[str, str]

    def cli_args(self, engine: str = "acp") -> list[str]:
        return ["acp"] if engine == "acp" else ["--input-format", "stream-json", "--output-format", "stream-json"]


def resolve_spawn_target(profile: str | None = None, home: Path | None = None,
                         env: dict[str, str] | None = None) -> SpawnTarget:
    e = dict(os.environ if env is None else env)
    home_path = home or Path(e.get("HOME") or os.path.expanduser("~"))
    if profile is None:
        profile = active_profile(env=e)
    binary = resolve_agy_binary(profile, home_path, e)
    gemini = kpaths.gemini_home_dir(profile, home_path)
    child_env = dict(e)
    child_env["AGY_BRIDGE_PROFILE"] = profile or ""
    return SpawnTarget(profile=profile, binary=binary, home=home_path,
                       gemini_home=gemini, env=child_env)
