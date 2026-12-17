"""Per-profile quota: herdr statusLine snapshot with live /usage fallback."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from bridge_kernel.process import is_pid_alive  # noqa: F401  (re-export convenience)

from .paths import profile_gemini_home, profile_launcher_bin
from .quota import fetch_agy_quota, quota_bar, reset_label

SNAPSHOT_FRESH_MS = 4 * 60 * 60 * 1000
SNAPSHOT_LABELS = {
    "gemini-5h": ("Gemini · 5h", 0),
    "gemini-weekly": ("Gemini · weekly", 1),
    "3p-5h": ("Claude/GPT · 5h", 2),
    "3p-weekly": ("Claude/GPT · weekly", 3),
}


def snapshot_sessions_dir(profile: str, home: Path | None = None) -> Path:
    base = home or Path.home()
    return profile_gemini_home(profile, base) / "antigravity-cli" / "herdr-usagebar" / "sessions"


def _read_snapshot_file(path: Path) -> dict[str, Any] | None:
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def read_herdr_snapshot(profile: str, now_ms: int | None = None,
                        home: Path | None = None) -> dict[str, Any] | None:
    directory = snapshot_sessions_dir(profile, home)
    try:
        names = [n for n in directory.iterdir() if n.suffix == ".json"]
    except OSError:
        return None
    best: tuple[Path, dict[str, Any], int] | None = None
    for path in names:
        snap = _read_snapshot_file(path)
        if snap is None:
            continue
        updated = snap.get("updated_at_ms")
        updated_at = int(updated) if isinstance(updated, (int, float)) and not isinstance(updated, bool) else 0
        if best is None or updated_at > best[2]:
            best = (path, snap, updated_at)
    if best is None:
        return None
    _, snap, updated_at = best
    buckets = []
    quota = snap.get("quota") if isinstance(snap.get("quota"), dict) else {}
    for bucket_id, raw in quota.items():
        if not isinstance(raw, dict):
            continue
        fraction = raw.get("remaining_fraction")
        if not isinstance(fraction, (int, float)) or isinstance(fraction, bool):
            continue
        label, rank = SNAPSHOT_LABELS.get(bucket_id, (bucket_id, 9))
        bucket = {"id": bucket_id, "label": label, "rank": rank,
                  "remainingFraction": max(0.0, min(1.0, float(fraction)))}
        if isinstance(raw.get("reset_time"), str) and raw["reset_time"]:
            bucket["resetTime"] = raw["reset_time"]
        buckets.append(bucket)
    buckets.sort(key=lambda b: b["rank"])
    current = int(datetime.now().timestamp() * 1000) if now_ms is None else now_ms
    fresh = updated_at > 0 and 0 <= current - updated_at <= SNAPSHOT_FRESH_MS
    result: dict[str, Any] = {"buckets": buckets, "fresh": fresh}
    for key, target in (("email", "email"), ("plan_tier", "planTier")):
        value = snap.get(key)
        if isinstance(value, str) and value:
            result[target] = value
    if updated_at > 0:
        result["updatedAtMs"] = updated_at
    return result


def report_to_buckets(report: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for gi, group in enumerate(report.get("groups", [])):
        name = group.get("name", "")
        prefix = "Gemini" if name == "Gemini Models" else ("Claude/GPT" if name == "Claude and GPT models" else name)
        for bucket in group.get("buckets", []):
            window = bucket.get("window", "unknown")
            label = f"{prefix} · {window}"
            item: dict[str, Any] = {
                "id": bucket.get("id") or f"{name}:{window}",
                "label": label,
                "rank": gi * 2 + (0 if window == "5h" else 1),
                "remainingFraction": bucket.get("remainingFraction", 0.0),
            }
            if bucket.get("resetTime"):
                item["resetTime"] = bucket["resetTime"]
            out.append(item)
    out.sort(key=lambda b: b["rank"])
    return out


def fetch_profile_quota(profile: str, *, now_ms: int | None = None, home: Path | None = None,
                        live_fetcher: Callable[[str], dict[str, Any] | None] | None = None) -> dict[str, Any]:
    snapshot = read_herdr_snapshot(profile, now_ms, home)
    base_home = home or Path.home()
    current = int(datetime.now().timestamp() * 1000) if now_ms is None else now_ms
    if snapshot and snapshot["fresh"] and snapshot["buckets"]:
        result = {"profile": profile, "source": "snapshot", "buckets": snapshot["buckets"]}
        for key in ("email", "planTier"):
            if snapshot.get(key):
                result[key] = snapshot[key]
        if snapshot.get("updatedAtMs") is not None:
            result["ageMs"] = current - snapshot["updatedAtMs"]
        return result
    if live_fetcher is None:
        launcher = str(profile_launcher_bin(profile, base_home))
        def live_fetcher(_binary: str):
            return fetch_agy_quota(launcher)
    report = live_fetcher(str(profile_launcher_bin(profile, base_home)))
    if report:
        result = {"profile": profile, "source": "live", "buckets": report_to_buckets(report)}
        for key in ("email", "planTier"):
            if snapshot and snapshot.get(key):
                result[key] = snapshot[key]
        return result
    if snapshot and snapshot["buckets"]:
        result = {"profile": profile, "source": "snapshot-stale", "buckets": snapshot["buckets"],
                  "error": "live /usage failed; showing the last statusLine snapshot"}
        for key in ("email", "planTier"):
            if snapshot.get(key):
                result[key] = snapshot[key]
        if snapshot.get("updatedAtMs") is not None:
            result["ageMs"] = current - snapshot["updatedAtMs"]
        return result
    return {"profile": profile, "source": "none", "buckets": [],
            "error": "no snapshot and /usage failed"}


def fetch_profiles_quota(profiles: list[str], *, now_ms: int | None = None,
                         home: Path | None = None,
                         live_fetcher: Callable[[str], dict[str, Any] | None] | None = None) -> list[dict[str, Any]]:
    return [fetch_profile_quota(p, now_ms=now_ms, home=home, live_fetcher=live_fetcher) for p in profiles]


def age_label(age_ms: int) -> str:
    minutes = max(0, round(age_ms / 60000))
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes}m ago"
    hours = round(minutes / 60)
    if hours < 48:
        return f"{hours}h ago"
    return f"{round(hours / 24)}d ago"


def format_profile_quota(result: dict[str, Any], active: str | None,
                         now: datetime | None = None) -> str:
    marker = ">" if result.get("profile") == active else " "
    identity = " · ".join(x for x in (result.get("email"), result.get("planTier")) if x)
    source = result.get("source")
    age = result.get("ageMs")
    if source == "snapshot":
        note = f"snapshot {age_label(age)}" if age is not None else "snapshot"
    elif source == "live":
        note = "live"
    elif source == "snapshot-stale":
        note = f"stale snapshot {age_label(age)}" if age is not None else "stale snapshot"
    else:
        note = "unavailable"
    head = f"{marker} agy-{result.get('profile')}{' · ' + identity if identity else ''}  ({note})"
    lines = [head]
    buckets = result.get("buckets") or []
    if not buckets:
        lines.append(f"    {result.get('error') or 'no quota data'}")
        return "\n".join(lines)
    pad = max(len(b["label"]) for b in buckets)
    for bucket in buckets:
        pct = round(float(bucket.get("remainingFraction", 0.0)) * 100)
        reset = ""
        if bucket.get("resetTime"):
            label = reset_label(bucket["resetTime"], now)
            reset = f" · {label}" if label else ""
        lines.append(f"    {bucket['label'].ljust(pad)}  {quota_bar(bucket['remainingFraction'])} {str(pct).rjust(3)}%{reset}")
    if result.get("error"):
        lines.append(f"    note: {result['error']}")
    return "\n".join(lines)


def format_profiles_quota(results: list[dict[str, Any]], active: str | None,
                          now: datetime | None = None) -> str:
    lines = ["Antigravity quota (per container profile)", ""]
    for i, result in enumerate(results):
        if i > 0:
            lines.append("")
        lines.append(format_profile_quota(result, active, now))
    return "\n".join(lines)
