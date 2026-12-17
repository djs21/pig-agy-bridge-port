"""Account login status and subscription-tier probes for diagnostics."""
from __future__ import annotations

import json
import re
from typing import Any, Callable

SIGNED_IN_RE = re.compile(r"Signed in as\s+([^\s(]+)(?:\s*\(([^)]+)\))?", re.IGNORECASE)


def parse_agy_login_status(stdout: str, exit_code: int | None) -> dict[str, Any]:
    match = SIGNED_IN_RE.search(stdout or "")
    if match and match.group(1):
        method = (match.group(2) or "").strip()
        result: dict[str, Any] = {"status": "signed_in", "email": match.group(1)}
        if method:
            result["method"] = method
        return result
    if exit_code is not None and exit_code != 0:
        return {"status": "signed_out"}
    return {"status": "unknown"}


def parse_acp_authenticate_tier(result: Any) -> str | None:
    if not isinstance(result, dict):
        return None
    meta = result.get("_meta")
    if not isinstance(meta, dict):
        return None
    agy = meta.get("antigravity")
    if not isinstance(agy, dict):
        return None
    tier = agy.get("tier")
    if not isinstance(tier, dict):
        return None
    name = tier.get("name")
    if not isinstance(name, str):
        return None
    trimmed = name.strip()
    return trimmed or None


def format_agy_account_line(account: dict[str, Any]) -> str:
    if account.get("status") == "signed_in":
        qualifier = account.get("plan") or account.get("method")
        return f"{account.get('email')} ({qualifier})" if qualifier else str(account.get("email"))
    if account.get("status") == "signed_out":
        return "not signed in (run `agy login` or `agy acp --login`)"
    return str(account.get("status", "unknown"))


def fetch_agy_account(binary: str = "agy", *,
                      status_runner: Callable[[str], tuple[str, int | None]] | None = None,
                      tier_runner: Callable[[str], str | None] | None = None) -> dict[str, Any]:
    from bridge_kernel.process import run_bounded
    if status_runner is not None:
        stdout, code = status_runner(binary)
    else:
        try:
            res = run_bounded([binary, "login", "--status"], timeout=5, max_output=16 * 1024)
            stdout, code = res.stdout, (res.status if not res.timed_out else None)
        except (OSError, ValueError):
            return {"status": "unavailable"}
    login = parse_agy_login_status(stdout, code)
    if login["status"] != "signed_in":
        return login
    plan = tier_runner(binary) if tier_runner is not None else None
    result = dict(login)
    if plan:
        result["plan"] = plan
    return result
