#!/usr/bin/env python3
"""Static + behavioral parity check between TS source and Python port."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridge_slices.approval.detect import KNOWN_GATE_PACKAGES  # noqa: E402
from bridge_slices.approval.gate import GATE_MARKER, map_native_to_shadow  # noqa: E402
from bridge_slices.approval.hook import GATED_AGY_TOOLS, GATE_GROUP_PREFIX, HOOK_GROUP  # noqa: E402
from bridge_slices.engine.acp.frame_pack import (FRAME_MARGIN_BYTES, HISTORY_URI,  # noqa: E402
                                          OUTBOUND_FRAME_BUDGET_BYTES)
from bridge_slices.engine.stream_json.settings import QUEUED_MESSAGES_SEND_IMMEDIATELY  # noqa: E402
from bridge_slices.engine.stream_json.sysprompt import SYS_AGENT_PREFIX  # noqa: E402
from bridge_slices.tools.background_watch import (CUSTOM_TYPE, WATCH_CAP_MS, WATCH_POLL_MS,  # noqa: E402
                                           WATCH_QUIET_MS)
from bridge_slices.tools.lean_agent import COMPACT_RETURN_SENTENCE, DIRECT_TOOL_NAMES, LEAN_AGENT_NAME  # noqa: E402
from bridge_slices.tools.skills import ACTIVATE_SKILL_TOOL_NAME  # noqa: E402
from bridge_slices.tools.web_tools import DEADLINE_MS, MAX_OUTPUT_BYTES, MAX_QUERY_CHARS, WEB_AGENT_PREFIX  # noqa: E402
from bridge_slices.turn.compaction_preempt import COMPACTION_PREEMPT_CAUSE, DEFAULT_CLOSE_TIMEOUT_MS  # noqa: E402


def _parse_ts_value(rest: str):
    rest = rest.lstrip()
    if not rest:
        return None
    if rest[0] in "\"'`":
        quote = rest[0]; out = []; i = 1
        while i < len(rest):
            ch = rest[i]
            if ch == "\\" and i + 1 < len(rest):
                out.append(rest[i + 1]); i += 2; continue
            if ch == quote:
                break
            out.append(ch); i += 1
        return "".join(out)
    if rest[0] == "[":
        depth = 0; i = 0
        for i, ch in enumerate(rest):
            if ch == "[": depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0: break
        block = rest[: i + 1]
        return [m.group(1) or m.group(2) for m in re.finditer(r'"([^"]+)"|\'([^\']+)\'', block)]
    raw = rest.split(";", 1)[0].strip()
    raw = raw.replace("_", "")
    if re.fullmatch(r"[0-9+*() .\-]+", raw):
        try: return int(eval(raw))
        except Exception:
            try: return float(eval(raw))
            except Exception: return raw
    return raw


def ts_val(ts_dir: Path, name: str):
    rx = re.compile(r"\b" + re.escape(name) + r"\s*(?::[^=]+)?=\s*")
    for f in ts_dir.glob("src/**/*.ts"):
        text = f.read_text(encoding="utf-8", errors="replace")
        m = rx.search(text)
        if m:
            val = _parse_ts_value(text[m.end():])
            if isinstance(val, list):
                return [x if isinstance(x, str) else (x[0] or x[1]) for x in val]
            return val
    return None


def run(ts_dir: Path) -> dict:
    checks = []
    def add(name, py, ts, ok=None):
        ok = (py == ts) if ok is None else ok
        checks.append({"name": name, "python": py, "ts": ts, "match": bool(ok)})
    add("HISTORY_URI", HISTORY_URI, (ts_val(ts_dir, "HISTORY_URI")))
    add("OUTBOUND_FRAME_BUDGET_BYTES", OUTBOUND_FRAME_BUDGET_BYTES, (ts_val(ts_dir, "OUTBOUND_FRAME_BUDGET_BYTES")))
    add("FRAME_MARGIN_BYTES", FRAME_MARGIN_BYTES, (ts_val(ts_dir, "FRAME_MARGIN_BYTES")))
    add("HOOK_GROUP", HOOK_GROUP, (ts_val(ts_dir, "HOOK_GROUP")))
    add("GATE_GROUP_PREFIX", GATE_GROUP_PREFIX, (ts_val(ts_dir, "GATE_GROUP_PREFIX")))
    add("GATED_AGY_TOOLS", GATED_AGY_TOOLS, (ts_val(ts_dir, "GATED_AGY_TOOLS")))
    add("GATE_MARKER", GATE_MARKER, (ts_val(ts_dir, "GATE_MARKER")))
    add("WATCH_POLL_MS", WATCH_POLL_MS, ts_val(ts_dir, "WATCH_POLL_MS"))
    add("WATCH_QUIET_MS", WATCH_QUIET_MS, ts_val(ts_dir, "WATCH_QUIET_MS"))
    add("WATCH_CAP_MS", WATCH_CAP_MS, ts_val(ts_dir, "WATCH_CAP_MS"))
    add("WEB_AGENT_PREFIX", WEB_AGENT_PREFIX, (ts_val(ts_dir, "WEB_AGENT_PREFIX")))
    add("MAX_QUERY_CHARS", MAX_QUERY_CHARS, ts_val(ts_dir, "MAX_QUERY_CHARS"))
    add("MAX_OUTPUT_BYTES", MAX_OUTPUT_BYTES, ts_val(ts_dir, "MAX_OUTPUT_BYTES"))
    add("DEADLINE_MS", DEADLINE_MS, ts_val(ts_dir, "DEADLINE_MS"))
    add("ACTIVATE_SKILL_TOOL_NAME", ACTIVATE_SKILL_TOOL_NAME, (ts_val(ts_dir, "ACTIVATE_SKILL_TOOL_NAME")))
    add("LEAN_AGENT_NAME", LEAN_AGENT_NAME, (ts_val(ts_dir, "LEAN_AGENT_NAME")))
    add("SYS_AGENT_PREFIX", SYS_AGENT_PREFIX, (ts_val(ts_dir, "SYS_AGENT_PREFIX")))
    add("QUEUED_MESSAGES_SEND_IMMEDIATELY", QUEUED_MESSAGES_SEND_IMMEDIATELY,
        (ts_val(ts_dir, "QUEUED_MESSAGES_SEND_IMMEDIATELY")))
    add("COMPACTION_PREEMPT_CAUSE", COMPACTION_PREEMPT_CAUSE, (ts_val(ts_dir, "COMPACTION_PREEMPT_CAUSE")))
    add("DEFAULT_CLOSE_TIMEOUT_MS", DEFAULT_CLOSE_TIMEOUT_MS, (ts_val(ts_dir, "DEFAULT_CLOSE_TIMEOUT_MS")))
    # direct tool names compare literal array
    ts_names = ts_val(ts_dir, "DIRECT_TOOL_NAMES")
    if isinstance(ts_names, list):
        add("DIRECT_TOOL_NAMES", DIRECT_TOOL_NAMES, ts_names)
    ts_pk = ts_val(ts_dir, "KNOWN_GATE_PACKAGES")
    if isinstance(ts_pk, list):
        add("KNOWN_GATE_PACKAGES", KNOWN_GATE_PACKAGES, ts_pk)
    # behavioral scenario: mapNativeToShadow expected values vs Python
    scenario = map_native_to_shadow("run_command", {"CommandLine": "echo hi", "Cwd": "/w"})
    add("map_native run_command", scenario, {"shadow": "bash", "input": {"command": "echo hi", "cwd": "/w"}})
    add("compact sentence", COMPACT_RETURN_SENTENCE,
        (ts_val(ts_dir, "COMPACT_RETURN_SENTENCE")))
    diffs = [c for c in checks if not c["match"]]
    return {"ok": len(diffs) == 0, "checked": len(checks), "diffs": diffs, "checks": checks}


def main() -> int:
    ts_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/pig-agy-bridge")
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "docs/parity-report.json"
    report = run(ts_dir)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": report["ok"], "checked": report["checked"], "diffs": len(report["diffs"])}))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
