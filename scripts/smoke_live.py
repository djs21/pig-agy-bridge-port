#!/usr/bin/env python3
"""Optional live smoke test against a real agy binary (never in unit suite).

Usage:
  AGY_LIVE_SMOKE=1 python3 scripts/smoke_live.py [--prompt "..."]
Skips cleanly with exit 0 unless AGY_LIVE_SMOKE=1 and a binary is available.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridge_kernel.redact import redact_text  # noqa: E402
from bridge_slices.profile.paths import resolve_agy_binary  # noqa: E402


def main(argv: list[str]) -> int:
    if os.environ.get("AGY_LIVE_SMOKE") != "1":
        print(json.dumps({"ok": True, "skipped": True, "reason": "AGY_LIVE_SMOKE!=1"}))
        return 0
    profile = os.environ.get("AGY_PROFILE")
    binary = resolve_agy_binary(profile)
    resolved = shutil.which(str(binary)) or (str(binary) if Path(str(binary)).exists() else None)
    if not resolved:
        print(json.dumps({"ok": True, "skipped": True, "reason": f"agy binary not found: {binary}"}))
        return 0
    prompt = "Reply with exactly: OK"
    if "--prompt" in argv:
        idx = argv.index("--prompt")
        if idx + 1 < len(argv):
            prompt = argv[idx + 1]
    try:
        ver = subprocess.run([resolved, "--version"], capture_output=True, text=True, timeout=20)
        version = redact_text((ver.stdout or ver.stderr or "").strip())
    except Exception as exc:
        print(json.dumps({"ok": False, "error": redact_text(str(exc))}))
        return 1
    with tempfile.TemporaryDirectory(prefix="agy-smoke-") as cwd:
        try:
            proc = subprocess.run([resolved, "-p", prompt, "--add-dir", cwd, "--mode", "plan"],
                                  cwd=cwd, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            print(json.dumps({"ok": False, "error": "live agy smoke timed out"}))
            return 1
        except Exception as exc:
            print(json.dumps({"ok": False, "error": redact_text(str(exc))}))
            return 1
    out = redact_text((proc.stdout or "").strip())
    ok = proc.returncode == 0 and bool(out)
    print(json.dumps({"ok": ok, "version": version, "returncode": proc.returncode,
                      "responsePreview": out[:500], "stderr": redact_text((proc.stderr or "").strip()[:500])}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
