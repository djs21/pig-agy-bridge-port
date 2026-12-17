"""direct-tools.txt parser: promote named Pi tools into the direct catalog."""
from __future__ import annotations

from pathlib import Path

from bridge_kernel.paths import extensions_data_dir

DIRECT_TOOLS_FILE = "direct-tools.txt"


def read_direct_tools(agent_dir: str | None = None) -> set[str]:
    if agent_dir is not None:
        data_dir = Path(agent_dir).parent / "extensions-data" / "estebanforge" / "pi-antigravity-bridge"
    else:
        data_dir = extensions_data_dir()
    try:
        text = (data_dir / DIRECT_TOOLS_FILE).read_text(encoding="utf-8").lstrip("\ufeff")
    except OSError:
        return set()
    out: set[str] = set()
    for line in text.splitlines():
        name = line.strip()
        if not name or name.startswith("#"):
            continue
        out.add(name)
    return out


def resolve_direct_tool_extras(engine: str, lean_agent: bool, agent_dir: str | None = None) -> set[str]:
    if engine != "acp" or lean_agent:
        return set()
    return read_direct_tools(agent_dir)
