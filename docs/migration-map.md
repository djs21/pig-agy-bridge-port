# Peta Migrasi TS -> Python — pig-agy-bridge

Sumber: clone TS `/tmp/pig-agy-bridge` commit `342e785` (71 file di `src/` + `extensions/index.ts`, total 22.082 LOC).
Target: `/home/kominfo/.pig/agent/extensions/pig-agy-bridge` dengan arsitektur `kernel/` + `slices/`, **setiap file produksi <=400 LOC**.

Keputusan pemetaan:
- File TS <=400 LOC dipetakan ke satu slice Python (boleh digabung bila slice sejenis).
- File TS >400 LOC ditandai **SPLIT** dan dipecah menjadi beberapa modul Python <=400 LOC (lihat bagian 2).
- `extensions/index.ts` menjadi `extension.py` tipis (<100 LOC) yang mendelegasikan wiring ke kernel/slices.

## 1. Inventaris lengkap 71 file TS

| # | File TS (relatif root repo TS) | LOC | Tanggung jawab | Kandidat slice Python | Status |
|---:|---|---:|---|---|---|
| 1 | `src/provider.ts` | 3522 | Orchestrasi provider `streamSimple`: prompt/digest, session key, parked tool round-trip, escalation/poll, steering, event stream | `slices/turn/prompt.py`, `slices/turn/digest.py`, `slices/turn/context.py`, `slices/session/binding.py`, `slices/turn/escalation.py`, `slices/turn/roundtrip.py`, `slices/turn/activity.py`, `slices/turn/runner.py`, `slices/turn/stream_simple.py`, `slices/turn/stream_emit.py` | SPLIT |
| 2 | `extensions/index.ts` | 2638 | Entry extension: registrasi provider/model, tools & MCP, hook sesi (`agent_start`, `message_update`, `session_*`, `model_select`), `/agy` command & subcommand, picker/TUI | `extension.py` (<100), `kernel/registration.py`, `slices/session/hooks.py`, `slices/tools/registration.py`, `slices/commands/command.py`, `slices/commands/handlers.py`, `slices/commands/status.py`, `slices/tui/agy_picker.py`, `slices/tui/engine_modal.py` | SPLIT |
| 3 | `src/ask-tool.ts` | 1244 | Tool delegasi `ask_antigravity`: deskripsi/schema, spawn proses agy, staging agent reviewer, render konteks & hasil | `slices/tools/ask_tool.py`, `slices/tools/ask_runner.py`, `slices/tools/ask_context.py`, `slices/agent/reviewer.py`, `slices/models/tool_models.py` | SPLIT |
| 4 | `src/acp/driver.ts` | 1131 | `AcpDriver` (TurnDriver): lifecycle sesi ACP, run turn streaming, cancel, reentry, snapshot | `slices/engine/acp/driver.py`, `slices/engine/acp/acp_turn.py`, `slices/engine/acp/lifecycle.py` | SPLIT |
| 5 | `src/driver.ts` | 908 | `StreamDriver` (TurnDriver): proses persisten stream-json, parsing activity/usage, cumulative resend, close/recycle | `slices/engine/stream_json/driver.py`, `slices/engine/stream_json/turn.py`, `slices/engine/stream_json/lifecycle.py` | SPLIT |
| 6 | `src/config.ts` | 753 | Schema & default config, path bridge/log, load/save, migrasi key legacy, warning konfigurasi | `kernel/config/models.py`, `kernel/config/load.py` | SPLIT |
| 7 | `src/acp/connection.ts` | 667 | `AcpConnection`: JSON-RPC ACP, handshake initialize, session op, permission request/park, parsing usage, translate error | `slices/engine/acp/connection.py`, `slices/engine/acp/permissions.py`, `slices/engine/acp/usage.py` | SPLIT |
| 8 | `src/mcp-server.ts` | 649 | HTTP MCP server bridge: token auth, tool handler, approval park, sweep/exit cleanup | `slices/mcp/server.py`, `slices/mcp/approval_park.py`, `slices/mcp/cleanup.py` | SPLIT |
| 9 | `src/patch-cleanup.ts` | 524 | Deteksi & restore patch legacy `pi.invokeTool` dari backup versioned | `slices/compat/patch_cleanup.py`, `slices/compat/patch_sites.py` | SPLIT |
| 10 | `src/models.ts` | 438 | Discovery katalog model via `agy models`, cache TTL per profile+binary, slug/effort, fallback model | `slices/models/catalog.py`, `slices/models/cache.py` | SPLIT |
| 11 | `src/mcp-registration.ts` | 372 | Registrasi/hapus bridge server di `mcp_config.json`, suppression marker, heal & sweep stale | `slices/mcp/registration.py` | OK |
| 12 | `src/web-tools.ts` | 339 | Tool web agent (`web_agent`) dan registrasi `runWebAgent` | `slices/tools/web_tools.py` | OK |
| 13 | `src/acp/events.ts` | 339 | Mapping `session/update` ACP -> activity/step/usage, `TextAccumulator`, stop reason | `slices/engine/acp/events.py` | OK |
| 14 | `src/runtime.ts` | 331 | Realm runtime: session live, bridge endpoint, path approval hook, reset untuk test | `kernel/runtime.py` | OK |
| 15 | `src/approval-hook.ts` | 326 | Staging hook gate approval ke workspace/ACP home, merge/remove group, sweep | `slices/approval/hooks.py` | OK |
| 16 | `src/tasks.ts` | 301 | Scan task agy, parse owner proses, tail log task | `slices/background/tasks.py` | OK |
| 17 | `src/history-sync.ts` | 299 | `SessionSyncCoordinator`: rekonsiliasi/checkpoint history PiG <-> agy | `slices/session/history_sync.py` | OK |
| 18 | `src/agy-version.ts` | 286 | Cek versi CLI agy, probe flag `--gemini-dir`, verdict & pesan update | `slices/profile/version.py` | OK |
| 19 | `src/bridge-catalog.ts` | 276 | Katalog tool bridge (`tool-info`/`call` schema), partisi direct tool vs proxied | `slices/tools/bridge_catalog.py` | OK |
| 20 | `src/background-watch.ts` | 275 | Arm/rearm background task watch, wake content, rearm plans | `slices/background/watch.py` | OK |
| 21 | `src/approval-gate.ts` | 268 | Shadow tool gate, marker schema, mapping native -> shadow, policy gate | `slices/approval/gate.py` | OK |
| 22 | `src/subagent-roster.ts` | 245 | `SubagentRoster` dan format roster subagent | `slices/agent/roster.py` | OK |
| 23 | `src/acp/jsonrpc.ts` | 243 | Codec JSON-RPC 2.0, session pending request, timeout & error | `slices/engine/acp/jsonrpc.py` | OK |
| 24 | `src/sessions.ts` | 234 | `SessionStore` (`sessions.json`): binding sesi per profile/engine | `slices/session/store.py` | OK |
| 25 | `src/profile-usage.ts` | 232 | Quota per profile: baca snapshot herdr + freshness, fallback live, formatter | `slices/profile/usage.py` | OK |
| 26 | `src/acp/history-sync.ts` | 230 | Sinkronisasi history ACP per turn/delta | `slices/engine/acp/history_sync.py` | OK |
| 27 | `src/history-projection.ts` | 221 | Proyeksi entri history PiG, semantic hash & checkpoint | `slices/session/history_projection.py` | OK |
| 28 | `src/account.ts` | 216 | Status login akun agy, parse tier auth, format info akun | `slices/profile/account.py` | OK |
| 29 | `src/engine-picker.ts` | 215 | Dialog pilih engine, warning stream-json, settings row engine | `slices/tui/engine_picker.py` | OK |
| 30 | `src/diff-render.ts` | 209 | Parse edit tool agy & render inline diff (git per file, cache per turn) | `slices/tools/diff_render.py` | OK |
| 31 | `src/driver-types.ts` | 208 | Kontrak tipe `TurnDriver`: request, outcome, activity, snapshot, handle | `slices/engine/types.py` | OK |
| 32 | `src/skills.ts` | 207 | Scan skill Pi, cari/aktifkan skill via tool `activate_skill` | `slices/tools/skills.py` | OK |
| 33 | `src/daily-log.ts` | 196 | Logger harian JSONL dengan level & opsi | `kernel/logging.py` | OK |
| 34 | `src/acp/frame-pack.ts` | 192 | Packing frame prompt ACP + image dengan budget byte | `slices/engine/acp/frame_pack.py` | OK |
| 35 | `src/stream-sanitizer.ts` | 180 | Sanitasi pesan sistem di dalam stream teks | `slices/engine/stream_json/sanitizer.py` | OK |
| 36 | `src/sysprompt-agent.ts` | 177 | Staging agent md untuk system prompt (carrier-safe scrub) | `slices/agent/sysprompt_agent.py` | OK |
| 37 | `src/usage.ts` | 174 | Fetch quota live `agy --print /usage`, parse & format report | `slices/profile/quota.py` | OK |
| 38 | `src/lean-agent.ts` | 166 | Staging agent md mode lean | `slices/agent/lean_agent.py` | OK |
| 39 | `src/stream-events.ts` | 162 | Parser baris event stream-json -> step/usage/result | `slices/engine/stream_json/events.py` | OK |
| 40 | `src/prompt-images.ts` | 161 | Staging image content-addressed & pembuatan image note | `slices/turn/prompt_images.py` | OK |
| 41 | `src/approval-detect.ts` | 161 | Deteksi extension permission gate & resolusi gate mode | `slices/approval/detect.py` | OK |
| 42 | `src/acp/home.ts` | 155 | Staging/sweep HOME terisolasi untuk sesi ACP dan bridge entry | `slices/engine/acp/home.py` | OK |
| 43 | `src/queued-messages.ts` | 153 | Pastikan default settings `Queued Messages` di gemini home | `slices/profile/queued_messages.py` | OK |
| 44 | `src/artifacts.ts` | 144 | Daftar artifact agy & perintah open | `slices/artifacts/store.py` | OK |
| 45 | `src/parked-turn.ts` | 125 | Ekstrak jawaban parked turn dari tail transkrip | `slices/turn/parked_turn.py` | OK |
| 46 | `src/agy-profile.ts` | 116 | Resolusi profile nlauncher: container home, launcher bin, listing, sanitize | `slices/profile/paths.py` | OK |
| 47 | `src/auth-state.ts` | 115 | Metadata auth Antigravity, deteksi error/notice auth | `slices/profile/auth_state.py` | OK |
| 48 | `src/acp/setup.ts` | 107 | Cleanup instalasi ACP terkelola | `slices/engine/acp/setup.py` | OK |
| 49 | `src/native-tools.ts` | 106 | Mapping tool read-only agy -> native tool Pi | `slices/tools/native_tools.py` | OK |
| 50 | `src/agy-install.ts` | 94 | Pesan instalasi/auth agy dan eksekusi install CLI | `slices/profile/install.py` | OK |
| 51 | `src/tasks-ui.ts` | 90 | Browser task di TUI | `slices/tui/tasks_ui.py` | OK |
| 52 | `src/artifacts-ui.ts` | 88 | Browser artifact di TUI | `slices/tui/artifacts_ui.py` | OK |
| 53 | `src/agy-setup.ts` | 81 | Offer setup/install agy melalui UI | `slices/tui/setup_offer.py` | OK |
| 54 | `src/compaction-preempt.ts` | 69 | Preempt parked turn saat compaction | `slices/turn/compaction_preempt.py` | OK |
| 55 | `src/agents.ts` | 64 | Parse/list agen agy dan validasi nama agen | `slices/agent/registry.py` | OK |
| 56 | `src/acp/usage-estimate.ts` | 59 | Estimasi token & sintesis usage fallback | `slices/engine/acp/usage_estimate.py` | OK |
| 57 | `src/quota-memo.ts` | 57 | Parse durasi reset & memo kuota | `slices/profile/quota_memo.py` | OK |
| 58 | `src/quota-notice.ts` | 55 | Deteksi notice kuota & pemetaan pesan error | `slices/profile/quota_notice.py` | OK |
| 59 | `src/poll-fold.ts` | 55 | Fold poll `bridge_poll_result` berurutan menjadi satu run entry | `slices/turn/poll_fold.py` | OK |
| 60 | `src/dialog-lock.ts` | 48 | Lock global untuk dialog UI | `kernel/locks.py` | OK |
| 61 | `src/redact.ts` | 43 | Redaksi teks sensitif | `kernel/redact.py` | OK |
| 62 | `src/atomic-write.ts` | 41 | Tulis file JSON atomik | `kernel/io.py` | OK |
| 63 | `src/native-fileops.ts` | 40 | Kumpulkan operasi file native dari tool call | `slices/tools/native_fileops.py` | OK |
| 64 | `src/direct-tools.ts` | 40 | Baca `direct-tools.txt` (visibility door) | `slices/tools/direct_tools.py` | OK |
| 65 | `src/profile-picker.ts` | 39 | Dialog pilih profile di TUI | `slices/tui/profile_picker.py` | OK |
| 66 | `src/frame-guard.ts` | 38 | Guard ukuran frame stdout & pembersihan noise line | `slices/engine/frame_guard.py` | OK |
| 67 | `src/executor-notice.ts` | 34 | Deteksi notice executor/backend error -> error retryable | `slices/turn/executor_notice.py` | OK |
| 68 | `src/prompt-append.ts` | 32 | Baca file `prompt-append.md` untuk steering door | `slices/turn/prompt_append.py` | OK |
| 69 | `src/agy-paths.ts` | 32 | Path brain root & conversation dir agy | `slices/profile/agy_paths.py` | OK |
| 70 | `src/agy-spawn.ts` | 26 | Spawn proses detached & kill process tree | `kernel/process.py` | OK |
| 71 | `src/handoff-toast.ts` | 21 | Toast handoff di TUI | `slices/tui/handoff_toast.py` | OK |

## 2. Rencana pecah file >400 LOC

Semua perkiraan LOC harus diverifikasi saat implementasi; target keras tiap file <=400 LOC.

### `src/provider.ts` (3522)
| Slice target | Isi | Estimasi LOC |
|---|---|---:|
| `slices/turn/prompt.py` | konstanta prompt, `buildFullPrompt`, `toolNotes`, `planSystemPrompt`, `hashSysPrompt` | ~380 |
| `slices/turn/digest.py` | `blocksToText`, render tool call/result, digest builder, fingerprint & compaction detector | ~360 |
| `slices/turn/context.py` | ekstraksi trailing user run, backlog shape, steered/late message extraction | ~360 |
| `slices/session/binding.py` | `sessionKey`, `rotateSessionOnCompaction`, staged agent map | ~130 |
| `slices/turn/escalation.py` | `EscalationRegistry`, `POLL_*` constants, `answerPoll`, `formatEscalatedAck`, `formatPollAnswer` | ~380 |
| `slices/turn/roundtrip.py` | `WrapperReplay`, `ToolRoundTrips`, `collectToolResults` | ~340 |
| `slices/turn/activity.py` | `emitToolUse`, `consumeActivity`, mapping arg file/query, native display events | ~290 |
| `slices/turn/runner.py` | orkestrasi `runTurnDriver` bagian dispatch/loop | ~380 |
| `slices/turn/session_flow.py` | bagian `runTurnDriver` untuk park/wake/steer/timeout | ~380 |
| `slices/turn/stream_simple.py` | `createStreamSimple` dan jembatan event stream provider | ~380 |
| `slices/turn/stream_emit.py` | helper `ensure*/append*/close*/finalize` stream | ~220 |

### `extensions/index.ts` (2638)
| Slice target | Isi | Estimasi LOC |
|---|---|---:|
| `extension.py` | `new_extension()`, `sys.path` bootstrap, delegasi wiring | <100 |
| `kernel/registration.py` | `resolveAgyBinary`, registrasi provider `antigravity`, model catalog refresh | ~260 |
| `slices/turn/session_hooks.py` | hook `agent_start`/`message_update`/`agent_end`/`model_select`/`session_before_compact`/`session_before_tree` | ~360 |
| `slices/session/hooks.py` | hook `session_start`/`session_shutdown`, MCP server & suppress/rearm lifecycle | ~380 |
| `slices/tools/registration.py` | registrasi tool direct/bridge/skills/ask/web/background watch | ~360 |
| `slices/commands/command.py` | router `/agy` dan dispatch subcommand | ~340 |
| `slices/commands/handlers.py` | handler subcommand (change/profile/quota/session/doctor/patch-cleanup dll.) | ~380 |
| `slices/commands/status.py` | `doctorDirectToolsLines`, `settingsRows`, `statusText` | ~100 |
| `slices/tui/agy_picker.py` | `openAgyPicker` | ~230 |
| `slices/tui/engine_modal.py` | `runEngineModal` | ~110 |

### `src/ask-tool.ts` (1244)
| Slice target | Isi | Estimasi LOC |
|---|---|---:|
| `slices/tools/ask_tool.py` | schema tool, deskripsi, `registerAskAntigravityTool` | ~360 |
| `slices/tools/ask_runner.py` | `runAgyProcess`, `shapeFinalText`, timeout/status streaming | ~300 |
| `slices/tools/ask_context.py` | `clampBlock`, `renderAgentMessagesMarkdown`, `askContextDir`, `AgyDetails` | ~250 |
| `slices/agent/reviewer.py` | `reviewerAgentMd`, `stageReviewerAgent`, `askAgentsRoot` | ~140 |
| `slices/models/tool_models.py` | `toolModelsFromRaw`, `discoverToolModels` | ~120 |

### `src/acp/driver.ts` (1131)
| Slice target | Isi | Estimasi LOC |
|---|---|---:|
| `slices/engine/acp/driver.py` | kelas `AcpDriver` inti: state turn, `run`, `reentry`, `pushExternal`, `kickIdle` | ~360 |
| `slices/engine/acp/acp_turn.py` | implementasi alur turn ACP, stream update, cancel, usage | ~340 |
| `slices/engine/acp/lifecycle.py` | `close`, `snapshot`, `acpMode`, helper deskripsi error | ~220 |

### `src/driver.ts` (908)
| Slice target | Isi | Estimasi LOC |
|---|---|---:|
| `slices/engine/stream_json/driver.py` | kelas `StreamDriver`: state, `run`, `reentry`, `kickIdle` | ~350 |
| `slices/engine/stream_json/turn.py` | loop turn stream-json, parsing events, activity/usage | ~340 |
| `slices/engine/stream_json/lifecycle.py` | `close`, `snapshot`, `waitForPidGroupExit`, cumulative resend helper | ~200 |

### `src/config.ts` (753)
| Slice target | Isi | Estimasi LOC |
|---|---|---:|
| `kernel/config/models.py` | tipe/interface config, default, konstanta batas | ~330 |
| `kernel/config/load.py` | path config, load/save, migrasi legacy, warning | ~380 |

### `src/acp/connection.ts` (667)
| Slice target | Isi | Estimasi LOC |
|---|---|---:|
| `slices/engine/acp/connection.py` | kelas `AcpConnection`: handshake, request, session op, error translate | ~380 |
| `slices/engine/acp/permissions.py` | `AcpPermissionRequest`/handler, park permission, mapping respon | ~160 |
| `slices/engine/acp/usage.py` | `parseAcpTurnUsage` dan helper usage koneksi | ~110 |

### `src/mcp-server.ts` (649)
| Slice target | Isi | Estimasi LOC |
|---|---|---:|
| `slices/mcp/server.py` | `startMcpServer`, HTTP handler, auth token, tool dispatch | ~340 |
| `slices/mcp/approval_park.py` | `ApprovalParkApi`, park timeout, decision mapping | ~200 |
| `slices/mcp/cleanup.py` | sweep stale bridge dirs, exit cleanup, helper PID | ~110 |

### `src/patch-cleanup.ts` (524)
| Slice target | Isi | Estimasi LOC |
|---|---|---:|
| `slices/compat/patch_cleanup.py` | `findPiRoot`, `patchStatus`, `restorePatch`, `PatchResult` | ~290 |
| `slices/compat/patch_sites.py` | tabel site/sentinel/versi patch legacy | ~220 |

### `src/models.ts` (438)
| Slice target | Isi | Estimasi LOC |
|---|---|---:|
| `slices/models/catalog.py` | `entriesFromRaw`, `toPiModel`, `spinAgyModelsRaw`/`discoverAgyModels`, fallback | ~290 |
| `slices/models/cache.py` | path cache per profile, TTL, refresh background | ~140 |

## 3. Rekap slice target

- `kernel/`: `bootstrap`/entry, `config/{models,load}`, `runtime`, `logging`, `io`, `locks`, `redact`, `process`, `registration`.
- `slices/models/`: `catalog`, `cache`, `tool_models`.
- `slices/profile/`: `paths`, `agy_paths`, `version`, `usage`, `quota`, `quota_memo`, `quota_notice`, `account`, `auth_state`, `install`, `queued_messages`.
- `slices/engine/`: `types`, `frame_guard`; `acp/{jsonrpc,connection,permissions,usage,events,frame_pack,driver,acp_turn,lifecycle,home,history_sync,setup,usage_estimate}`; `stream_json/{driver,turn,lifecycle,events,sanitizer}`.
- `slices/session/`: `store`, `binding`, `hooks`, `history_sync`, `history_projection`.
- `slices/turn/`: `prompt`, `prompt_append`, `prompt_images`, `digest`, `context`, `escalation`, `roundtrip`, `activity`, `runner`, `session_flow`, `stream_simple`, `stream_emit`, `parked_turn`, `poll_fold`, `compaction_preempt`, `executor_notice`, `session_hooks`.
- `slices/mcp/`: `server`, `approval_park`, `cleanup`, `registration`.
- `slices/tools/`: `bridge_catalog`, `direct_tools`, `native_tools`, `native_fileops`, `diff_render`, `skills`, `ask_tool`, `ask_runner`, `ask_context`, `web_tools`, `registration`.
- `slices/approval/`: `detect`, `gate`, `hooks`.
- `slices/agent/`: `registry`, `roster`, `reviewer`, `lean_agent`, `sysprompt_agent`.
- `slices/background/`: `tasks`, `watch`.
- `slices/artifacts/`: `store`.
- `slices/commands/`: `command`, `handlers`, `status`.
- `slices/tui/`: `agy_picker`, `engine_modal`, `engine_picker`, `profile_picker`, `tasks_ui`, `artifacts_ui`, `setup_offer`, `handoff_toast`.
- `slices/compat/`: `patch_cleanup`, `patch_sites`.

## 4. Verifikasi cakupan

- Jumlah file TS terpetakan: **71/71** (70 di `src/` + `extensions/index.ts`).
- Total LOC: **22.082**.
- File >400 LOC yang wajib dipecah: **10** — `provider.ts`, `extensions/index.ts`, `ask-tool.ts`, `acp/driver.ts`, `driver.ts`, `config.ts`, `acp/connection.ts`, `mcp-server.ts`, `patch-cleanup.ts`, `models.ts`.
