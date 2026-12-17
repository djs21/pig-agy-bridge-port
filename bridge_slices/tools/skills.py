"""Pi Agent Skills catalog scanner and activate_skill bridge tool."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

ACTIVATE_SKILL_TOOL_NAME = "activate_skill"
MAX_DEPTH = 16
SKILL_DESC_MAX = 160
CONFIG_DIR_NAME = ".pi"


def parse_frontmatter(raw: str) -> dict[str, str]:
    m = re.match(r"^---\r?\n([\s\S]*?)\r?\n---", raw)
    if not m:
        return {}
    out: dict[str, str] = {}
    for line in m.group(1).splitlines():
        nm = re.match(r"^name:\s*(.+)$", line)
        if nm and "name" not in out:
            out["name"] = nm.group(1).strip()
        dm = re.match(r"^description:\s*(.+)$", line)
        if dm and "description" not in out:
            out["description"] = dm.group(1).strip()
    return out


def skill_locations(*, project_dir: str | Path | None = None, home: str | Path | None = None,
                    agent_dir: str | Path | None = None) -> list[dict[str, str]]:
    home_p = Path(home) if home is not None else Path.home()
    agent_p = Path(agent_dir) if agent_dir is not None else home_p / ".pi" / "agent"
    out = [{"dir": str(agent_p / "skills"), "style": "pi"},
           {"dir": str(home_p / ".agents" / "skills"), "style": "agents"}]
    if project_dir is None:
        return out
    proj = Path(project_dir)
    out.append({"dir": str(proj / CONFIG_DIR_NAME / "skills"), "style": "pi"})
    cur = proj.resolve()
    while True:
        out.append({"dir": str(cur / ".agents" / "skills"), "style": "agents"})
        if cur.parent == cur or (cur / ".git").exists():
            break
        cur = cur.parent
    return out


def _read_skill_file(file_path: Path, fallback_name: str) -> dict[str, str] | None:
    try:
        raw = file_path.read_text(encoding="utf-8").lstrip("\ufeff")
    except Exception:
        return None
    fm = parse_frontmatter(raw)
    description = (fm.get("description") or "").strip()
    if not description:
        return None
    return {"name": (fm.get("name") or fallback_name).strip() or fallback_name,
            "description": re.sub(r"\s+", " ", description)[:SKILL_DESC_MAX],
            "filePath": str(file_path), "dir": str(file_path.parent)}


def _scan_location(loc: dict[str, str]) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    def walk(dir_path: Path, depth: int) -> None:
        if depth > MAX_DEPTH:
            return
        try:
            entries = sorted(dir_path.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            if entry.name.startswith("."):
                continue
            try:
                is_dir = entry.is_dir()
            except OSError:
                continue
            if is_dir:
                skill_md = entry / "SKILL.md"
                if skill_md.exists():
                    skill = _read_skill_file(skill_md, entry.name)
                    if skill: found.append(skill)
                else:
                    walk(entry, depth + 1)
                continue
            if not entry.name.endswith(".md") or entry.name == "SKILL.md":
                continue
            standalone = depth == 0 if loc["style"] == "pi" else depth > 0
            if not standalone:
                continue
            skill = _read_skill_file(entry, entry.name[:-3])
            if skill: found.append(skill)
    walk(Path(loc["dir"]), 0)
    return found


def scan_skills(*, project_dir: str | Path | None = None, home: str | Path | None = None,
                agent_dir: str | Path | None = None) -> list[dict[str, str]]:
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for loc in skill_locations(project_dir=project_dir, home=home, agent_dir=agent_dir):
        for skill in _scan_location(loc):
            if skill["name"] in seen:
                continue
            seen.add(skill["name"]); out.append(skill)
    return out


def find_skill_by_name(skills: list[dict[str, str]], name: str) -> dict[str, str] | None:
    for s in skills:
        if s["name"] == name:
            return s
    return None


def catalog_summary(skills: list[dict[str, str]]) -> str:
    return "\n".join(f"- {s['name']}: {s['description']}" for s in skills)


def read_skill_body(skill: dict[str, str]) -> str:
    try:
        return Path(skill["filePath"]).read_text(encoding="utf-8")
    except Exception as exc:
        return f"failed to read skill: {exc}"


def activate_skill_schema(skills: list[dict[str, str]]) -> dict[str, Any]:
    return {"type": "object", "properties": {"name": {
        "type": "string", "enum": [s["name"] for s in skills],
        "description": "Skill name from the catalog in this tool's description."}}, "required": ["name"]}


def is_trusted_skill(skill: dict[str, str], roots: list[str] | None = None) -> bool:
    """Trust gate: the skill dir and SKILL.md must resolve inside a skill root."""
    try:
        real_dir = Path(skill["dir"]).resolve()
        real_file = Path(skill["filePath"]).resolve()
    except OSError:
        return False
    if not real_file.is_relative_to(real_dir):
        return False
    if roots is None:
        return True
    for root in roots:
        try:
            if real_dir.is_relative_to(Path(root).resolve()):
                return True
        except OSError:
            continue
    return False


def activate_skill_tool(skills: list[dict[str, str]], *, roots: list[str] | None = None) -> dict[str, Any]:
    def execute(params: dict[str, Any], **kw: Any) -> dict[str, Any]:
        name = params.get("name") if isinstance(params, dict) else None
        if not isinstance(name, str) or not name.strip():
            return {"content": [{"type": "text", "text": "name must be a non-empty string"}], "isError": True, "details": {}}
        skill = find_skill_by_name(skills, name.strip())
        if skill is None:
            return {"content": [{"type": "text", "text": f"unknown skill: {name}"}], "isError": True, "details": {}}
        if not is_trusted_skill(skill, roots):
            return {"content": [{"type": "text", "text": f"skill is outside trusted roots: {name}"}], "isError": True, "details": {}}
        body = read_skill_body(skill)
        text = f"{body}\n\n[skill directory: {skill['dir']}]"
        return {"content": [{"type": "text", "text": text}], "details": {"skill": skill}, "isError": body.startswith("failed to read skill:")}
    description = ("Activate a pi Agent Skill; returns the full SKILL.md and bundled resource directory.\nCatalog:\n"
                   + catalog_summary(skills)) if skills else "Activate a pi Agent Skill (no skills available)."
    return {"name": ACTIVATE_SKILL_TOOL_NAME, "description": description,
            "parameters": activate_skill_schema(skills), "execute": execute}


def register_activate_skill(api: Any, skills: list[dict[str, str]], *, roots: list[str] | None = None) -> dict[str, Any]:
    tool = activate_skill_tool(skills, roots=roots)
    register = getattr(api, "register_tool", None) if api is not None else None
    if callable(register):
        try: register(tool, tool["execute"])
        except Exception: pass
    return tool
