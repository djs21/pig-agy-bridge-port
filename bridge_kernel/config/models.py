"""Config schema, defaults and primitive parsers (mirrors src/config.ts)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

DEFAULT_ENGINE = "acp"
ENGINES = ("acp", "stream-json")
MODES = ("accept-edits", "plan")
THINKING_TIERS = ("low", "medium", "high", "xhigh")
BRIDGE_TOOLS = ("none", "mcp", "all", "codemode")
USAGE_ESTIMATES = ("estimate", "direct", "off")
GATE_MODES = ("auto", "shadow", "dedicated", "off")
GATE_ASK_MODES = ("ask", "allow", "deny")
HANDOFF_MODES = ("digest", "sync")

MAX_TURN_CAP_MIN = 1440
DEFAULT_ACP_DIGEST_MAX_CHARS = 24000
MIN_ACP_DIGEST_MAX_CHARS = 4000
MAX_ACP_DIGEST_MAX_CHARS = 120000
MIN_ACP_SESSION_TIMEOUT_MS = 1000
MAX_ACP_SESSION_TIMEOUT_MS = 300000

BOOLISH_TRUE = {"1", "true", "on"}
BOOLISH_FALSE = {"0", "false", "off"}


@dataclass
class AcpConfig:
    usage_estimate: str = "estimate"
    session_timeout_ms: int = 20000
    session_retry_on_timeout: bool = False
    digest_max_chars: int = DEFAULT_ACP_DIGEST_MAX_CHARS
    lean_agent_opt_in: bool = False


@dataclass
class GateConfig:
    gate_mode: str = "auto"
    mode: str = "ask"


@dataclass
class Config:
    engine: str = DEFAULT_ENGINE
    acp: AcpConfig = field(default_factory=AcpConfig)
    mode: str = "accept-edits"
    handoff: str = "digest"
    read_only: bool = False
    skip_permissions: bool = True
    default_model: str = "gemini-4-hydrogen"
    default_thinking: str = "medium"
    ask_tool: bool = True
    web_tools: bool = False
    background_watch: bool = True
    bridge_tools: str = "all"
    escalate_long_tools: list[str] = field(default_factory=list)
    digest: bool = True
    system_prompt: bool = True
    turn_timeout_min: int = 0
    inactivity_timeout_min: int = 5
    agent: str | None = None
    profile: str | None = None
    approvals: GateConfig = field(default_factory=GateConfig)
    patch_cleanup_notified: bool = False
    stream_json_acknowledged: bool = False
    parse_warnings: list[str] = field(default_factory=list)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "engine": self.engine, "mode": self.mode, "handoff": self.handoff,
            "readOnly": self.read_only, "skipPermissions": self.skip_permissions,
            "defaultModel": self.default_model, "defaultThinking": self.default_thinking,
            "askTool": self.ask_tool, "webTools": self.web_tools,
            "backgroundWatch": self.background_watch, "bridgeTools": self.bridge_tools,
            "escalateLongTools": list(self.escalate_long_tools), "digest": self.digest,
            "systemPrompt": self.system_prompt, "turnTimeoutMin": self.turn_timeout_min,
            "inactivityTimeoutMin": self.inactivity_timeout_min, "agent": self.agent,
            "profile": self.profile,
            "approvals": {"gateMode": self.approvals.gate_mode, "mode": self.approvals.mode},
            "acp": {
                "usageEstimate": self.acp.usage_estimate,
                "sessionTimeoutMs": self.acp.session_timeout_ms,
                "sessionRetryOnTimeout": self.acp.session_retry_on_timeout,
                "digestMaxChars": self.acp.digest_max_chars,
                "leanAgentOptIn": self.acp.lean_agent_opt_in,
            },
        }


def parse_boolish_literal(raw: Any) -> bool | None:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and not isinstance(raw, bool) and raw in (0, 1):
        return raw == 1
    if isinstance(raw, str):
        value = raw.strip().lower()
        if value in BOOLISH_TRUE:
            return True
        if value in BOOLISH_FALSE:
            return False
    return None


def parse_boolish(raw: Any, label: str, fallback: bool, warnings: list[str]) -> bool:
    value = parse_boolish_literal(raw)
    if value is not None:
        return value
    if raw is None:
        return fallback
    warnings.append(
        f"{label}: {json_repr(raw)} is not a recognized boolean (true/false, on/off, 1/0); using default {fallback}"
    )
    return fallback


def parse_read_only_value(raw: Any, warnings: list[str]) -> bool:
    value = parse_boolish_literal(raw)
    if value is not None:
        return value
    if isinstance(raw, str) and raw == "":
        return False
    if raw is None:
        return False
    warnings.append(
        f"readOnly: {json_repr(raw)} is not a recognized boolean (true/false, on/off, 1/0); failing closed to true"
    )
    return True


def json_repr(value: Any) -> str:
    import json
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(value)


def default_turn_timeout_min(tty: bool = False) -> int:
    return 0 if tty else 20


def parse_cap_minutes(raw: Any, fallback: int) -> int:
    if raw is None or str(raw).strip() == "":
        return fallback
    try:
        number = float(str(raw).strip()) if not isinstance(raw, (int, float)) else float(raw)
    except ValueError:
        return fallback
    if number != number or number in (float("inf"), float("-inf")):
        return fallback
    if number == 0:
        return 0
    if number >= 1 and number <= MAX_TURN_CAP_MIN and number.is_integer():
        return int(number)
    return fallback


def parse_session_timeout_ms(raw: Any, fallback: int) -> int:
    if raw is None or str(raw).strip() == "":
        return fallback
    try:
        number = float(str(raw).strip()) if not isinstance(raw, (int, float)) else float(raw)
    except ValueError:
        return fallback
    if not number.is_integer():
        return fallback
    value = int(number)
    if MIN_ACP_SESSION_TIMEOUT_MS <= value <= MAX_ACP_SESSION_TIMEOUT_MS:
        return value
    return fallback


def parse_digest_max_chars(raw: Any, fallback: int, label: str | None = None,
                            warnings: list[str] | None = None) -> int:
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return fallback
    try:
        number = float(str(raw).strip()) if not isinstance(raw, (int, float)) and not isinstance(raw, bool) else float(raw)
    except ValueError:
        number = float("nan")
    if number == number and number.is_integer() and MIN_ACP_DIGEST_MAX_CHARS <= number <= MAX_ACP_DIGEST_MAX_CHARS:
        return int(number)
    if label and warnings is not None:
        warnings.append(
            f"{label}: {json_repr(raw)} is not an integer in {MIN_ACP_DIGEST_MAX_CHARS}..{MAX_ACP_DIGEST_MAX_CHARS}; using default {fallback}"
        )
    return fallback


def normalize_agent_name(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    text = "".join(ch for ch in raw if ch >= " " and ch != "\x7f").strip()
    text = " ".join(text.split())[:80]
    if not text or text in (".", "..") or "/" in text or "\\" in text:
        return None
    return text
