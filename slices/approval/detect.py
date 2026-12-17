"""Third-party permission-extension detection for the approval gate."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

KNOWN_GATE_PACKAGES = [
    "@gotgenes/pi-permission-system", "@zhushanwen/pi-permission", "pi-permission-system",
    "@xzzpig/pi-permission-system", "@diegopetrucci/pi-permission-gate", "pi-permission-modes",
    "@inobit/pi-permission", "@thurstonsand/pi-permissions", "@monroewilliams/pi-permission-system",
    "@rhedbull/pi-permissions",
]


def _contains_name(lower: str, name: str) -> bool:
    idx = lower.find(name)
    while idx >= 0:
        before = lower[idx - 1] if idx > 0 else ""
        after = lower[idx + len(name)] if idx + len(name) < len(lower) else ""
        ok_before = before == "" or before in ":/@"
        ok_after = after == "" or after == "@" or not (after.isalnum() or after in "_-")
        if ok_before and ok_after:
            return True
        idx = lower.find(name, idx + 1)
    return False


def _name_matches_package(entry: str) -> str | None:
    lower = entry.lower()
    best: str | None = None
    for name in KNOWN_GATE_PACKAGES:
        if _contains_name(lower, name) and (best is None or len(name) > len(best)):
            best = name
    return best


def _packages_from(file_path: Path) -> list[str]:
    try:
        parsed = json.loads(file_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    raw = parsed.get("packages") if isinstance(parsed, dict) else None
    if not isinstance(raw, list):
        return []
    return [e for e in raw if isinstance(e, str)]


def detect_permission_gate_extensions(*, home: str | Path | None = None, cwd: str | Path | None = None,
                                      agent_dir: str | Path | None = None,
                                      settings_files: list[str] | None = None) -> list[dict[str, str]]:
    home_p = Path(home) if home is not None else Path.home()
    cwd_p = Path(cwd) if cwd is not None else Path.cwd()
    agent_p = Path(agent_dir) if agent_dir is not None else home_p / ".pi" / "agent"
    hits: list[dict[str, str]] = []
    seen: set[str] = set()
    candidates = [Path(f) for f in (settings_files or [])] + [agent_p / "settings.json", cwd_p / ".pi" / "settings.json"]
    for file_path in candidates:
        for entry in _packages_from(file_path):
            name = _name_matches_package(entry)
            if name and name not in seen:
                seen.add(name); hits.append({"name": name, "evidence": f"settings:{file_path}"})
    markers = [
        (agent_p / "extensions" / "pi-permission-system", "@gotgenes/pi-permission-system"),
        (agent_p / "pi-permissions.jsonc", "@monroewilliams/pi-permission-system"),
        (home_p / ".pi" / "agent" / "extensions" / "permissions.json", "@rhedbull/pi-permissions"),
        (cwd_p / ".pi" / "agent" / "pi-permissions.jsonc", "@gotgenes/pi-permission-system"),
    ]
    for marker, name in markers:
        if name not in seen:
            try:
                marker.stat()
                seen.add(name); hits.append({"name": name, "evidence": f"config:{marker}"})
            except OSError:
                pass
    return hits


def resolve_gate_mode(gate_mode: str, hits: list[dict[str, Any]]) -> str:
    if gate_mode == "off":
        return "off"
    if gate_mode in ("shadow", "dedicated"):
        return gate_mode
    return "shadow" if hits else "off"
