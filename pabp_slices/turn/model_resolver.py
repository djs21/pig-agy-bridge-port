"""Resolve requested model/thinking tier against the agy model catalog."""
from __future__ import annotations

from typing import Any, Iterable

VALID_THINKING = ("off", "minimal", "low", "medium", "high", "xhigh")


def normalize_catalog(catalog: Iterable[Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in catalog or []:
        if isinstance(item, dict):
            out.append(item)
        elif hasattr(item, "to_dict"):
            out.append(item.to_dict())
    return out


def _matches(entry: dict[str, Any], requested: str) -> bool:
    rid = requested.strip().lower()
    if not rid:
        return False
    values = [entry.get("id"), entry.get("full"), entry.get("base"), entry.get("slug")]
    normalized = {str(v).strip().lower() for v in values if isinstance(v, str) and v}
    if rid in normalized:
        return True
    if rid == str(entry.get("base") or "").lower() and entry.get("thinkingLevelMap"):
        return True
    return False


def resolve_model(requested: str | None, catalog: list[dict[str, Any]] | None,
                  default_model: str | None = None) -> dict[str, Any] | None:
    entries = normalize_catalog(catalog)
    for candidate in (requested, default_model):
        if candidate:
            for entry in entries:
                if _matches(entry, candidate):
                    return entry
    return entries[0] if entries else None


def available_efforts(entry: dict[str, Any] | None) -> list[str]:
    if not entry:
        return []
    mapping = entry.get("thinkingLevelMap")
    if isinstance(mapping, dict) and mapping:
        levels = {str(v) for v in mapping.values() if isinstance(v, str) and v != "off"}
        return [lvl for lvl in VALID_THINKING if lvl in levels]
    return ["low", "medium", "high"]


def resolve_effort(requested_effort: str | None, default_thinking: str | None,
                   entry: dict[str, Any] | None) -> str | None:
    """Resolve UI effort to a concrete ACP thought_level value.

    Returns None when no thought_level option should be sent (off/unavailable),
    otherwise the mapped wire value ("low".."xhigh").
    """
    efforts = available_efforts(entry)
    mapping = entry.get("thinkingLevelMap") if isinstance(entry, dict) else None
    if not isinstance(mapping, dict):
        mapping = {}
    candidate = requested_effort or default_thinking or "medium"
    if candidate not in VALID_THINKING:
        candidate = "medium"
    if candidate == "off":
        return None
    if candidate in mapping:
        mapped = mapping[candidate]
        return mapped if isinstance(mapped, str) and mapped and mapped != "off" else None
    if candidate in efforts and candidate != "off":
        return candidate
    # Fallback: the entry's default/first available concrete effort.
    for lvl in ("high", "medium", "low", "xhigh", "minimal"):
        if lvl in efforts and lvl != "off":
            return mapping.get(lvl, lvl) if isinstance(mapping.get(lvl, lvl), str) else lvl
    return None


def resolve_request(requested_model: str | None, requested_effort: str | None,
                    catalog: Iterable[Any] | None, default_model: str | None = None,
                    default_thinking: str | None = "medium") -> dict[str, Any]:
    entries = normalize_catalog(catalog)
    entry = resolve_model(requested_model, entries, default_model)
    if entry is None:
        raise ValueError("no antigravity models available in catalog")
    model_value = entry.get("full") or entry.get("base") or entry.get("id")
    effort_value = resolve_effort(requested_effort, default_thinking, entry)
    return {"entry": entry, "model": str(model_value), "effort": effort_value,
            "config": [("model", str(model_value))] + ([("thought_level", effort_value)] if effort_value else [])}


def apply_session_config(conn: Any, session_id: str, resolved: dict[str, Any]) -> list[dict[str, Any]]:
    applied: list[dict[str, Any]] = []
    for config_id, value in resolved.get("config", []):
        conn.set_config_option(session_id, config_id, value)
        applied.append({"configId": config_id, "value": value})
    return applied
