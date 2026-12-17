# Prioritas & Acceptance Parity — pig-agy-bridge Python

Sumber: 71 file TS (`/tmp/pig-agy-bridge`, 22.082 LOC) dan `docs/migration-map.md`.

| Fitur | File TS utama | Slice Python | Prioritas | Risiko |
|---|---|---|---|---|
| Provider ACP: stream_simple, streaming text/thinking/tool/usage, stop/error | `provider.ts`, `acp/{driver,connection,events,frame-pack}.ts` | `pabp_slices/engine/acp/*`, `pabp_slices/turn/*` | P0 | Tinggi: kontrak event SDK + framing JSON-RPC |
| Resume / session load / cancel / cleanup proses | `acp/{connection,driver}.ts`, `sessions.ts` | `pabp_slices/engine/acp/*`, `pabp_slices/session/*` | P0 | Tinggi: lifecycle & zombie process |
| Profile nlauncher + switch langsung tanpa reload | `agy-profile.ts`, `extensions/index.ts` | `pabp_slices/profile/*`, `pabp_slices/commands/*` | P0 | Tinggi: path & recycle backend |
| Config dasar: schema, default, env, persist atomik, readOnly fail-closed | `config.ts`, `atomic-write.ts` | `pabp_kernel/config/*`, `pabp_kernel/io.py` | P0 | Sedang: precedence env/file |
| Session store + binding per engine/profile | `sessions.ts` | `pabp_slices/session/store.py` | P0 | Sedang: penulisan bersamaan |
| Timeout turn, inactivity, stall guard | `provider.ts`, `driver.ts`, `acp/driver.ts` | `pabp_slices/turn/runner.py` | P0 | Sedang |
| MCP server loopback + tool bridge round-trip | `mcp-server.ts`, `mcp-registration.ts`, `bridge-catalog.ts` | `pabp_slices/mcp/*`, `pabp_slices/tools/bridge_catalog.py` | P1 | Tinggi: parked call / deadlock |
| Long call: still-running, poll 110s, handoff 3 poll, eskalasi 30m | `provider.ts`, `parked-turn.ts`, `poll-fold.ts` | `pabp_slices/turn/{escalation,roundtrip,poll_fold}.py` | P1 | Tinggi: timing |
| Permukaan command `/agy` (status, toggle, bridge/tools/web, engine/profile, doctor, auth/clear/stop) | `extensions/index.ts` | `pabp_slices/commands/*`, `pabp_slices/tui/*` | P1 | Sedang |
| Stream-json fallback engine | `driver.ts`, `stream-events.ts`, `stream-sanitizer.ts` | `pabp_slices/engine/stream_json/*` | P1 | Sedang |
| Approval gate + hooks + deteksi extension | `approval-*.ts` | `pabp_slices/approval/*` | P1 | Tinggi: fail-closed & file asing |
| History sync / digest / projection | `history-*.ts`, `acp/history-sync.ts` | `pabp_slices/session/*`, `pabp_slices/engine/acp/history_sync.py` | P1 | Sedang |
| AskAntigravity delegation + suppression | `ask-tool.ts`, `mcp-registration.ts` | `pabp_slices/tools/ask_*.py`, `pabp_slices/agent/*` | P1 | Sedang: rekursi |
| Web tools | `web-tools.ts` | `pabp_slices/tools/web_tools.py` | P1 | Rendah |
| Artifacts & tasks browser | `artifacts*.ts`, `tasks*.ts` | `pabp_slices/artifacts/*`, `pabp_slices/background/tasks.py`, `pabp_slices/tui/*` | P2 | Rendah |
| Background watch | `background-watch.ts` | `pabp_slices/background/watch.py` | P2 | Sedang |
| Skills + `activate_skill` | `skills.ts` | `pabp_slices/tools/skills.py` | P2 | Rendah |
| Lean mode, patch cleanup, subagent roster, notice legacy | `lean-agent.ts`, `patch-cleanup.ts`, `subagent-roster.ts`, `agents.ts`, `executor-notice.ts` | `pabp_slices/agent/*`, `pabp_slices/compat/*`, `pabp_slices/turn/*` | P2 | Rendah |

## Acceptance parity
- **P0**: `pig install ... --validate-only --json` lulus; provider `antigravity` muncul; fake ACP server membuktikan handshake, satu turn streaming text+usage, resume turn kedua, cancel, dan proses mati bersih; `/agy change <profile>` mengganti launcher/path tanpa reload; config + warning + readOnly fail-closed teruji.
- **P1**: server MCP loopback ber-token mengekspos tool aktif, parked round-trip berhasil dengan fake PiG, long-call >20s menjawab STILL RUNNING dan selesai lewat poll/handoff; seluruh subcommand `/agy` utama ada dan teruji; stream-json fallback mengalirkan event setara; approval gate fail-closed; digest/sync deterministik.
- **P2**: fitur P2 punya implementasi + test unit/fixture, tidak mengubah perilaku default P0/P1.
- **Global**: setiap file produksi <=400 LOC; `scripts/check.sh` menjalankan test + LOC guard + validate pig dan exit 0; tidak ada pemanggilan agy nyata di test default.
