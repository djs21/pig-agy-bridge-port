"""Default install runner using bounded subprocess execution."""
from __future__ import annotations

from typing import Any

from bridge_kernel.process import run_bounded


def run_installer(spec: dict[str, Any], timeout_ms: int) -> dict[str, Any]:
    result = run_bounded([spec["command"], *spec["args"]], timeout=max(1.0, timeout_ms / 1000.0),
                         max_output=64000)
    output = "\n".join(x for x in (result.stdout.strip(), result.stderr.strip()) if x)
    if result.timed_out:
        raise RuntimeError("Antigravity CLI installer exceeded 10 minutes")
    return {"code": result.status, "output": output[-64000:]}
