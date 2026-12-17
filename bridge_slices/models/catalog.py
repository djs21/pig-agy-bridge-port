"""`agy models` output parser, effort mapping and pi model projection."""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from typing import Any, Iterable

from bridge_kernel.process import run_bounded

DISCOVERY_TIMEOUT_MS = 8000
MODELS_OUTPUT_CAP_BYTES = 1024 * 1024
AGY_EFFORT_ORDER = ("low", "medium", "high", "xhigh")
EFFORT_RANK = {name: i for i, name in enumerate(AGY_EFFORT_ORDER)}
TIER_RE = re.compile(r"^(.+)-(xhigh|high|medium|low)$")
MODEL_LINE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._]*-[A-Za-z0-9._-]*$")
EFFORT_CAPABLE_FAMILIES = (re.compile(r"^gemini-"), re.compile(r"^claude-"))
HIDDEN_FAMILY_RE = re.compile(r"^gpt-oss-")


@dataclass
class ModelEntry:
    full: str
    id: str
    efforts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"full": self.full, "id": self.id}
        if self.efforts:
            out["efforts"] = list(self.efforts)
        return out


FALLBACK_MODELS = [
    ModelEntry("gemini-4-hydrogen", "gemini-4-hydrogen", ["low", "medium", "high"]),
    ModelEntry("gemini-3.8-flash", "gemini-3-8-flash", ["low", "medium", "high"]),
    ModelEntry("gemini-3.1-pro", "gemini-3-1-pro", ["low", "high"]),
    ModelEntry("claude-sonnet-5-5", "claude-sonnet-5-5", ["low", "medium", "high"]),
]


def slugify(full: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", full.lower())
    return text.strip("-")


def to_agy_effort(reasoning: str | None, efforts: Iterable[str]) -> str:
    available = list(efforts) or ["low"]
    mapping = {
        "minimal": "low", "low": "low", "medium": "medium",
        "xhigh": "xhigh", "high": "high", "max": "high",
    }
    candidate = mapping.get(reasoning or "", available[0])
    if candidate in available:
        return candidate
    start = AGY_EFFORT_ORDER.index(candidate) if candidate in AGY_EFFORT_ORDER else 0
    for name in AGY_EFFORT_ORDER[start:]:
        if name in available:
            return name
    for name in reversed(AGY_EFFORT_ORDER[:start]):
        if name in available:
            return name
    return available[0]


def entries_from_raw(raw: str) -> list[ModelEntry]:
    groups: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for line in (raw or "").splitlines():
        parts = line.strip().split()
        slug = parts[0] if parts else ""
        if not slug or not MODEL_LINE_RE.match(slug) or HIDDEN_FAMILY_RE.match(slug):
            continue
        match = TIER_RE.match(slug)
        base = match.group(1) if match else slug
        tier = match.group(2) if match else None
        if base not in groups:
            groups[base] = {"lines": [], "tiers": set()}
            order.append(base)
        groups[base]["lines"].append(slug)
        if tier:
            groups[base]["tiers"].add(tier)
    entries: list[ModelEntry] = []
    for base in order:
        group = groups[base]
        efforts = sorted(group["tiers"], key=lambda name: EFFORT_RANK.get(name, 99))
        if len(efforts) >= 2 and any(p.match(base) for p in EFFORT_CAPABLE_FAMILIES):
            entries.append(ModelEntry(full=base, id=slugify(base), efforts=efforts))
        else:
            for line in group["lines"]:
                entries.append(ModelEntry(full=line, id=slugify(line), efforts=[]))
    return [entry for entry in entries if entry.id]


def thinking_level_map_for(efforts: Iterable[str]) -> dict[str, str | None]:
    available = set(efforts)
    mapping: dict[str, str | None] = {"off": None, "minimal": None}
    for level in AGY_EFFORT_ORDER:
        if level not in available:
            mapping[level] = None
    if "xhigh" in available:
        mapping["xhigh"] = "xhigh"
    return mapping


def to_pi_model(entry: ModelEntry, input_kinds: list[str] | None = None,
                provider: str = "antigravity") -> dict[str, Any]:
    effort_driven = bool(entry.efforts)
    model: dict[str, Any] = {
        "id": entry.id,
        "name": entry.full,
        "api": "agy-bridge",
        "provider": provider,
        "baseUrl": "agy-bridge://antigravity",
        "reasoning": effort_driven,
        "label": "agy bridge",
        "input": list(input_kinds or ["text", "image"]),
        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
        "contextWindow": 1_000_000,
        "maxTokens": 65_536,
    }
    if effort_driven:
        model["thinkingLevelMap"] = thinking_level_map_for(entry.efforts)
    return model


def to_pi_models(entries: Iterable[ModelEntry], input_kinds: list[str] | None = None,
                 provider: str = "antigravity") -> list[dict[str, Any]]:
    return [to_pi_model(entry, input_kinds, provider) for entry in entries]


def spawn_agy_raw(binary: str, args: list[str], timeout_ms: int = DISCOVERY_TIMEOUT_MS,
                  cap_bytes: int = MODELS_OUTPUT_CAP_BYTES) -> str:
    try:
        result = run_bounded([binary] + list(args), timeout=max(0.05, timeout_ms / 1000.0),
                             max_output=cap_bytes)
    except (OSError, ValueError):
        return ""
    if result.timed_out or result.status != 0:
        return ""
    return result.stdout[:cap_bytes]


def spawn_agy_models_raw(binary: str) -> str:
    return spawn_agy_raw(binary, ["models"])


def discover_agy_models(binary: str) -> list[ModelEntry]:
    return entries_from_raw(spawn_agy_models_raw(binary))
