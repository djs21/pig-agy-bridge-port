"""ACP error translation (auth remediation, timeout hints)."""
from __future__ import annotations

from bridge_slices.engine.acp.jsonrpc import JsonRpcResponseError, JsonRpcTimeoutError


class AcpAuthError(Exception):
    pass


def translate_error(method: str, err: Exception) -> Exception:
    if isinstance(err, AcpAuthError):
        return err
    if isinstance(err, JsonRpcTimeoutError):
        if method in ("session/new", "session/load"):
            hint = ("initialize succeeded, so agy acp is running; check network/proxy reachability "
                    "to Google APIs or agy sign-in")
            if hint in str(err):
                return err
            return JsonRpcTimeoutError(err.method, err.timeout_ms, f"{err} ({hint})")
        return err
    if isinstance(err, JsonRpcResponseError):
        if err.code == -32000:
            detail = err.data.get("message") if isinstance(err.data, dict) else None
            detail_text = f": {detail}" if isinstance(detail, str) else f": {err}"
            return AcpAuthError(
                f"ACP authentication required for {method}{detail_text}. Run agy in your terminal "
                "and complete Google sign-in, then restart pi.")
        return err
    if isinstance(err, Exception):
        return err
    return RuntimeError(f"ACP {method} failed: {err}")
