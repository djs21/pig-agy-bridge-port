# Audit API PiG Python SDK vs kebutuhan pig-agy-bridge

SDK: `/home/kominfo/.pig/state/pigsdk/sdk-py-56c370fe6b6106c4/pig_sdk` (PiG 1.9.0).

## Provider
- `Extension.register_provider(name, config)` menerima dict berisi `models`, `api`, `baseUrl`, `apiKey`, `streamSimple` (callable disimpan SDK, host menerima deklarasi). Callback `streamSimple(model, context, options)` menerima `ProviderStreamOptions(values, signal, on_payload, on_response, on_provider_stream_event)`.
- `create_assistant_message_event_stream()` + `push()`/`end()`: event `start`, `text_start`, `text_delta`, `text_end`, `thinking_start`, `thinking_delta`, `thinking_end`, `toolcall_start/delta/end` (kontrak pi-ai), `done` (dengan `message`), `error` (dengan `error`). Dipakai spike dan terverifikasi.
- Binding provider dilepas host saat shutdown/reload; `unregister_provider(name)` tersedia; re-register langsung berlaku setelah `run()`.
- **Gap**: tidak ada helper cost calculator Pi (`calculateCost`) di SDK Python; kita hitung cost sendiri dari `cost` model. `options.signal` adalah `ProviderSignal` (Event) yang bisa di-`subscribe`.

## Tool, command, event, session, UI
- `Extension.tool(name, description, schema, handler)` / `register_tool(ToolDefinition)`; `Extension.command(name, description, handler)`; `Extension.on_event(EVENT_*, handler)`; `Extension.entry_renderer(...)`/`message_renderer(...)`.
- Event constants lengkap: `EVENT_SESSION_START`, `SESSION_SHUTDOWN`, `SESSION_BEFORE_COMPACT`, `SESSION_COMPACT`, `SESSION_COMPACT_FAILED`, `SESSION_BEFORE_TREE`, `AGENT_START`, `AGENT_END`, `AGENT_SETTLED`, `MESSAGE_UPDATE`, `MODEL_SELECT`, `TOOL_EXECUTION_*`, `TOOL_CALL`, `TOOL_RESULT`, `BEFORE_AGENT_START`.
- Context: `session_manager`, `get_entries()`, `get_branch()`, `get_session_id()`, `get_cwd()`, `append_entry(custom_type, data)`, `send_message`, `send_user_message`, `notify`, `set_status`, `clear_status`, `select`, `confirm`, `has_ui`, `ui` tetap via method; `get_all_tools()`, `get_active_tools()`, `set_active_tools()`, `model_registry`, `set_model()`, `compact()`, `abort()`, `is_idle()`, `on_update()`.
- **Gap**: penamaan berbeda dari TS (`ctx.ui.notify` -> `ctx.notify`, `ctx.ui.select` -> `ctx.select`, `ctx.hasUI` -> `ctx.has_ui()`, `sessionManager.getEntries` -> `ctx.get_entries()`). Helper adaptor di `bridge_kernel/runtime.py`.

## MCP
- `Extension.register_mcp_server(name, config)` / `Context.register_mcp_server` tersedia untuk mendaftarkan MCP server ke host PiG (bukan untuk agy).
- Untuk bridge ke agy kita tetap butuh HTTP loopback stdlib (`http.server`), karena agy membaca `mcp_config.json` dan memanggil HTTP sendiri; SDK tidak menyediakan server HTTP.
- `Context.get_all_tools()` / `get_active_tools()` memberi skema tool aktif untuk catalog MCP.
- **Keputusan desain**: server HTTP loopback di `bridge_slices/mcp/server.py` (127.0.0.1, token header), parked round-trip di memori proses extension; tidak bergantung API host tambahan.

## Risiko & fallback
1. Tidak ada `calculateCost` -> implementasi `bridge_slices/engine/usage.py`.
2. Tidak ada event `toolUse` terpisah dari stream provider; untuk parked tool kita emit blok `toolCall` di `AssistantMessage` + `stopReason="toolUse"` sesuai kontrak pi-ai (diuji dengan fake driver).
3. `ui.custom`/overlay TUI kompleks -> gunakan `select`/`confirm`/`notify`/`set_status`; picker engine/profile memakai `ctx.select` dan fallback headless.
4. `get_entries()`/branch tersedia; proyeksi digest dilakukan di `bridge_slices/session/history_projection.py`.
