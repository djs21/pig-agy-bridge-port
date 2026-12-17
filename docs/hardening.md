# Security & filesystem hardening audit

Scope: Python port of pig-agy-bridge (`extension.py`, `bridge_kernel/`, `bridge_slices/`).

## Auth / network / process boundary
- MCP bridge HTTP server binds `127.0.0.1` only on an ephemeral port under `/mcp`.
- Every request requires header `x-bridge-token`; comparison uses `hmac.compare_digest`; tokens shorter than 16 chars are rejected.
- Request bodies are capped (413 above 4 MiB); GET is 405, unknown path 404, wrong content type 415, malformed JSON 400.
- MCP protocol errors use bounded JSON-RPC errors; unknown tools return `isError: true` without executing anything.
- Agent processes are spawned without a shell via argv lists (`kernel.process.spawn_detached`, `subprocess` argv) and placed in their own session/process group. Cancellation/timeouts call `kill_process_tree` (SIGTERM then SIGKILL escalation) and close pipes so child processes cannot leak.
- Approval gate policy defaults fail-closed: non-interactive `ask` denies; forged/stale tickets raise before policy; aborted signals deny; policy exceptions deny.
- Web delegates validate URLs and allow only http/https; answers require an observed allowed tool step (`search_web`/`read_url_content`), otherwise fail closed.
- AskAntigravity refuses when active provider is already antigravity or readOnly is enabled, validates model leading `-`, timeout bounds, and cleans up staged reviewer agent dirs in all exits (best-effort even after kill).

## Filesystem / secrets / redaction
- Config, session store, MCP config, suppression marker, staged agents and hooks are written atomically with `0600` file mode; private dirs use `0700` (or umask-respecting creation where appropriate).
- Artifacts scan canonicalizes once, rejects symlinks and paths escaping the conversation brain root; open only allows discovered artifacts.
- Skills scanner skips hidden entries and `activate_skill` enforces root containment after `resolve()` (symlink escapes denied).
- Approval hooks merge preserves foreign groups but fails closed if this session's usable group is missing/corrupt; workspace sweep only removes dead-pid owned groups and ignores symlinked hooks files.
- Temp agents (web/reviewer/system-prompt/lean) use nonce or content-addressed names and dead-pid/mtime orphan sweeps; lean staging turns a staged symlink junction into a real dir so the write never leaks into the user's global `~/.gemini`.
- Secret redaction covers API keys, bearer tokens, Authorization/cookie headers, query credentials, JWT-style tokens and key=value secrets; applied to MCP secrets in logs, stderr tails, error messages and doctor output.
- Live smoke tests are opt-in (`AGY_LIVE_SMOKE=1`) and never run as part of unit tests.

## Verification
- `tests/test_security_hardening.py`, `tests/test_mcp_server.py`, `tests/test_approval.py`,
  `tests/test_artifacts_tasks.py`, `tests/test_skills.py`, `tests/test_web_tools.py`,
  `tests/test_ask_tool.py`, `tests/test_config.py`, `tests/test_session_store.py`.
