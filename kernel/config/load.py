"""Load/save/migrate config.json with env overrides and warning surface."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .. import paths
from ..io import atomic_write_json, read_json
from .models import (
    BRIDGE_TOOLS, DEFAULT_ACP_DIGEST_MAX_CHARS, DEFAULT_ENGINE, ENGINES, GATE_ASK_MODES,
    GATE_MODES, HANDOFF_MODES, MAX_TURN_CAP_MIN, MODES, THINKING_TIERS, USAGE_ESTIMATES,
    AcpConfig, Config, GateConfig, default_turn_timeout_min, json_repr, normalize_agent_name,
    parse_boolish, parse_boolish_literal, parse_cap_minutes, parse_digest_max_chars,
    parse_read_only_value, parse_session_timeout_ms,
)

RETIRED_ACP_KEYS = ("bin", "permissions", "leanAgent")


def read_config_file(config_file: Path) -> dict[str, Any]:
    data = read_json(config_file, default=None)
    return data if isinstance(data, dict) else {}


def env_of(env: dict[str, str] | None) -> dict[str, str]:
    return dict(os.environ if env is None else env)


def narrow_engine(raw: Any) -> str:
    text = str(raw).lower()
    return text if text in ENGINES else DEFAULT_ENGINE


def config_warnings_message(warnings: list[str]) -> str:
    retired = sum(1 for w in warnings if "is retired" in w)
    unparseable = len(warnings) - retired
    parts = []
    if unparseable:
        suffix = "" if unparseable == 1 else "s"
        parts.append(f"{unparseable} unparseable value{suffix} fell back to defaults (readOnly fails closed)")
    if retired:
        suffix = "" if retired == 1 else "s"
        parts.append(f"{retired} retired config name{suffix} ignored")
    return f"config.json: {'; '.join(parts)}; run /agy doctor for details."


def load_config(config_file: str | Path | None = None, env: dict[str, str] | None = None,
                tty: bool | None = None) -> Config:
    e = env_of(env)
    path = Path(config_file) if config_file is not None else paths.config_path(e)
    fresh = not path.exists()
    file = read_config_file(path)
    warnings: list[str] = []

    engine_fallback = DEFAULT_ENGINE if (fresh or "engine" in file) else "stream-json"
    engine = narrow_engine(e.get("AGY_ENGINE", file.get("engine", engine_fallback)))

    if "AGY_MODE" in e:
        mode = "plan" if e["AGY_MODE"] == "plan" else "accept-edits"
    else:
        mode = "plan" if file.get("mode") == "plan" else "accept-edits"

    handoff_raw = str(e.get("AGY_HANDOFF", file.get("handoff", "digest"))).lower()
    if handoff_raw in HANDOFF_MODES:
        handoff = handoff_raw
    else:
        warnings.append(f"handoff: {handoff_raw} is not digest|sync; using digest")
        handoff = "digest"

    if "AGY_SKIP_PERMISSIONS" in e:
        raw = e["AGY_SKIP_PERMISSIONS"]
        skip_permissions = raw == "1" or raw.lower() == "true"
    else:
        skip_permissions = parse_boolish(file.get("skipPermissions"), "skipPermissions", True, warnings)

    if "AGY_READONLY" in e:
        raw = e["AGY_READONLY"]
        read_only = False if raw == "" else raw.strip().lower() not in ("0", "false", "off")
    else:
        read_only = parse_read_only_value(file.get("readOnly"), warnings)

    model_raw = e.get("AGY_DEFAULT_MODEL", file.get("defaultModel", "gemini-4-hydrogen"))
    default_model = model_raw.strip() if isinstance(model_raw, str) and model_raw.strip() else "gemini-4-hydrogen"

    think_raw = str(e.get("AGY_DEFAULT_THINKING", file.get("defaultThinking", "medium"))).lower()
    default_thinking = think_raw if think_raw in THINKING_TIERS and think_raw != "xhigh" else "medium"
    if think_raw == "xhigh":
        default_thinking = "xhigh"

    def env_bool(name: str, fallback: bool) -> bool:
        if name not in e:
            return fallback
        return e[name].lower() in ("1", "true", "on")

    ask_tool = env_bool("AGY_ASK_TOOL", parse_boolish(file.get("askTool"), "askTool", True, warnings))
    web_tools = env_bool("AGY_WEB_TOOLS", parse_boolish(file.get("webTools"), "webTools", False, warnings))

    if "AGY_BACKGROUND_WATCH" in e:
        parsed = parse_boolish_literal(e["AGY_BACKGROUND_WATCH"])
        if parsed is None:
            warnings.append(
                f"AGY_BACKGROUND_WATCH: {json_repr(e['AGY_BACKGROUND_WATCH'])} is not a recognized boolean (true/false, on/off, 1/0); using default True"
            )
            parsed = True
        background_watch = parsed
    else:
        background_watch = parse_boolish(file.get("backgroundWatch"), "backgroundWatch", True, warnings)

    bridge_raw = str(e.get("AGY_BRIDGE_TOOLS", file.get("bridgeTools", "all"))).lower()
    if bridge_raw in BRIDGE_TOOLS:
        bridge_tools = bridge_raw
    else:
        warnings.append(f"bridgeTools: {bridge_raw} is not all|mcp|codemode|none; using all")
        bridge_tools = "all"

    long_raw = e.get("AGY_ESCALATE_LONG_TOOLS", file.get("escalateLongTools"))
    parts = long_raw.split(",") if isinstance(long_raw, str) else (long_raw if isinstance(long_raw, list) else [])
    escalate_long_tools = [s.strip() for s in parts if isinstance(s, str) and s.strip()][:32]

    digest = env_bool("AGY_DIGEST", parse_boolish(file.get("digest"), "digest", True, warnings))
    system_prompt = env_bool("AGY_SYSTEM_PROMPT", parse_boolish(file.get("systemPrompt"), "systemPrompt", True, warnings))

    tty_value = bool(tty) if tty is not None else False
    turn_timeout = parse_cap_minutes(
        e.get("AGY_TURN_TIMEOUT_MIN", file.get("turnTimeoutMin")), default_turn_timeout_min(tty_value)
    )
    inactivity = parse_cap_minutes(
        e.get("AGY_INACTIVITY_TIMEOUT_MIN", file.get("inactivityTimeoutMin")), 5
    )

    approvals_raw = file.get("approvals") if isinstance(file.get("approvals"), dict) else {}
    gate_raw = str(e.get("AGY_APPROVALS", approvals_raw.get("gateMode", "auto"))).lower()
    gate_mode = gate_raw if gate_raw in GATE_MODES else "auto"
    ask_gate_raw = str(e.get("AGY_APPROVALS_MODE", approvals_raw.get("mode", "ask"))).lower()
    gate_ask_mode = ask_gate_raw if ask_gate_raw in GATE_ASK_MODES else "ask"

    file_acp = file.get("acp") if isinstance(file.get("acp"), dict) else {}
    usage_raw = str(e.get("AGY_USAGE_ESTIMATE", file_acp.get("usageEstimate", "estimate"))).lower()
    usage_estimate = usage_raw if usage_raw in USAGE_ESTIMATES else "estimate"
    session_timeout = parse_session_timeout_ms(
        e.get("AGY_ACP_SESSION_TIMEOUT_MS", file_acp.get("sessionTimeoutMs")), 20000
    )
    if "AGY_ACP_SESSION_RETRY" in e:
        session_retry = e["AGY_ACP_SESSION_RETRY"].lower() in ("1", "true", "on")
    else:
        session_retry = parse_boolish(file_acp.get("sessionRetryOnTimeout"), "acp.sessionRetryOnTimeout", False, warnings)
    if "AGY_ACP_DIGEST_MAX_CHARS" in e:
        digest_max = parse_digest_max_chars(e["AGY_ACP_DIGEST_MAX_CHARS"], DEFAULT_ACP_DIGEST_MAX_CHARS,
                                            "AGY_ACP_DIGEST_MAX_CHARS", warnings)
    else:
        digest_max = parse_digest_max_chars(file_acp.get("digestMaxChars"), DEFAULT_ACP_DIGEST_MAX_CHARS,
                                            "acp.digestMaxChars", warnings)
    if parse_boolish_literal(file_acp.get("leanAgent")) is True:
        warnings.append("acp.leanAgent is retired and ignored; set acp.leanAgentOptIn to enable lean")
    if "AGY_ACP_LEAN_AGENT_OPT_IN" in e:
        parsed = parse_boolish_literal(e["AGY_ACP_LEAN_AGENT_OPT_IN"])
        if parsed is None:
            warnings.append(
                f"AGY_ACP_LEAN_AGENT_OPT_IN: {json_repr(e['AGY_ACP_LEAN_AGENT_OPT_IN'])} is not a recognized boolean (true/false, on/off, 1/0); using default False"
            )
            parsed = False
        lean_opt_in = parsed
    else:
        lean_opt_in = parse_boolish(file_acp.get("leanAgentOptIn"), "acp.leanAgentOptIn", False, warnings)
    if parse_boolish_literal(e.get("AGY_ACP_LEAN_AGENT")) is True:
        warnings.append("AGY_ACP_LEAN_AGENT is retired and ignored; unset it, or set AGY_ACP_LEAN_AGENT_OPT_IN to enable lean")

    agent_raw = e.get("AGY_AGENT", file.get("agent"))
    agent = normalize_agent_name(agent_raw)

    profile_raw = e.get("AGY_PROFILE", file.get("profile"))
    profile: str | None = None
    if profile_raw is not None:
        if not isinstance(profile_raw, str):
            warnings.append(f"profile: {json_repr(profile_raw)} is not a string; ignoring")
        else:
            cleaned = profile_raw.strip()
            if cleaned == "":
                profile = None
            else:
                profile = paths.sanitize_profile_name(cleaned)
                if profile is None:
                    warnings.append(
                        f"profile: {json_repr(profile_raw)} is not a valid profile name (letters, digits, dot, dash, underscore); ignoring"
                    )

    return Config(
        engine=engine,
        acp=AcpConfig(usage_estimate, session_timeout, session_retry, digest_max, lean_opt_in),
        mode=mode, handoff=handoff, read_only=read_only, skip_permissions=skip_permissions,
        default_model=default_model, default_thinking=default_thinking, ask_tool=ask_tool,
        web_tools=web_tools, background_watch=background_watch, bridge_tools=bridge_tools,
        escalate_long_tools=escalate_long_tools, digest=digest, system_prompt=system_prompt,
        turn_timeout_min=turn_timeout, inactivity_timeout_min=inactivity, agent=agent,
        profile=profile, approvals=GateConfig(gate_mode, gate_ask_mode),
        patch_cleanup_notified=file.get("patchCleanupNotified") is True,
        stream_json_acknowledged=file.get("streamJsonAcknowledged") is True,
        parse_warnings=warnings,
    )


def save_config(patch: dict[str, Any], config_file: str | Path | None = None,
                env: dict[str, str] | None = None) -> Config:
    e = env_of(env)
    path = Path(config_file) if config_file is not None else paths.config_path(e)
    existing = read_config_file(path)
    file_acp = existing.get("acp") if isinstance(existing.get("acp"), dict) else {}
    file_appr = existing.get("approvals") if isinstance(existing.get("approvals"), dict) else {}
    persisted_engine = patch.get("engine", existing.get("engine", "stream-json" if path.exists() else DEFAULT_ENGINE))

    patch_acp = patch.get("acp") if isinstance(patch.get("acp"), dict) else {}
    merged_acp = {
        "usageEstimate": patch_acp.get("usageEstimate", file_acp.get("usageEstimate", "estimate")),
        "sessionTimeoutMs": parse_session_timeout_ms(
            patch_acp.get("sessionTimeoutMs", file_acp.get("sessionTimeoutMs")), 20000),
        "sessionRetryOnTimeout": patch_acp.get("sessionRetryOnTimeout",
            parse_boolish_literal(file_acp.get("sessionRetryOnTimeout")) or False),
        "digestMaxChars": parse_digest_max_chars(
            patch_acp.get("digestMaxChars", file_acp.get("digestMaxChars")), DEFAULT_ACP_DIGEST_MAX_CHARS),
        "leanAgentOptIn": patch_acp.get("leanAgentOptIn",
            parse_boolish_literal(file_acp.get("leanAgentOptIn")) or False),
    }
    merged = dict(existing)
    merged.update({k: v for k, v in patch.items() if k not in ("acp", "parseWarnings")})
    if "approvals" in patch or "approvals" in existing:
        patch_appr = patch.get("approvals") if isinstance(patch.get("approvals"), dict) else {}
        merged["approvals"] = {
            "gateMode": patch_appr.get("gateMode", file_appr.get("gateMode", "auto")),
            "mode": patch_appr.get("mode", file_appr.get("mode", "ask")),
        }
    merged["acp"] = merged_acp
    merged["engine"] = narrow_engine(persisted_engine)
    merged.pop("parseWarnings", None)
    merged.pop("acpBin", None)
    atomic_write_json(path, merged, mode=0o600)
    return load_config(path, env=e)


def remove_legacy_acp_bin(config_file: str | Path | None = None, env: dict[str, str] | None = None) -> bool:
    path = Path(config_file) if config_file is not None else paths.config_path(env)
    file = read_config_file(path)
    acp = file.get("acp")
    if not isinstance(acp, dict) or "bin" not in acp:
        return False
    del acp["bin"]
    atomic_write_json(path, file, mode=0o600)
    return True


def migrate_stale_digest_default(config_file: str | Path | None = None,
                                 env: dict[str, str] | None = None) -> bool:
    e = env_of(env)
    if "AGY_DIGEST" in e:
        return False
    path = Path(config_file) if config_file is not None else paths.config_path(e)
    file = read_config_file(path)
    if file.get("digestMigrated") or file.get("digest") is not False:
        return False
    save_config({"digest": True, "digestMigrated": True}, path, env=e)
    return True
