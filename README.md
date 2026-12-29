# pig-agy-bridge

Port Python (PiG extension) dari `pig-agy-bridge` TypeScript: menghubungkan **PiG** dengan
**Antigravity CLI (`agy`)** sebagai provider model, lengkap dengan command `/agy`, MCP loopback,
tool delegation, approval gate, dan fallback `stream-json`.

## Fitur

- **Provider PiG** (`antigravity`, bisa di-override): streaming text/thinking/tool/usage melalui
  ACP (`agy acp`) dengan resume session dan fallback engine `stream-json`. Untuk ACP,
  `usage.totalTokens` adalah estimasi konteks pesan aktif PiG, bukan total pemakaian turn `agy`.
  Angka input, output, cache, dan biaya tetap berasal dari jalur usage ACP.
- **Command `/agy`** dan `/agy-stop`: status, doctor, auth, clear, stop, toggle bridge/tools/web/ask,
  engine/profile/model/thinking/timeout/mode/digest/handoff/background/readonly/skip-permissions/
  lean/usage/quota, serta browser artifacts/tasks.
- **Profile nlauncher**: `/agy change agys` memakai launcher `~/bin/agys` dan profil
  `~/.nlauncher/config/agys`, tanpa reload extension. Profil legacy `~/kontainer-config/agy-*`
  tetap didukung. Jalankan `/agy change off` untuk kembali ke `agy` default.
- **MCP loopback** (`127.0.0.1` + token header `x-bridge-token`): bridge tool PiG ke `agy` dengan
  parked round-trip dan long-call poll/handoff.
- **AskAntigravity**: delegasi satu-shot ke reviewer `agy` (alias `gemini`/`antigravity`/`agy`).
- **Web tools** (`agy_web_search`, `agy_read_url`) dengan validasi URL/query dan gating tool.
- **Skills**: discovery `SKILL.md` + tool `activate_skill` dengan trust-gate.
- **Approval gate**: deteksi extension permission, shadow tool fail-closed, hook PreToolUse,
  ticket registry, dan workspace sweep.
- **Background watch**: memantau task background dan mengirim wake message saat selesai/quiet/cap.
- **Artifacts & tasks browser**: scan aman di bawah direktori percakapan dan UI overlay/fallback.
- **Hardening**: spawn tanpa shell, kill process tree, atomic write `0600`/`0700`, redaksi secret,
  path containment, dan opt-in live smoke test.

## Struktur

```text
extension.py          # entry point PiG: new_extension() -> pig_sdk.Extension
pabp_kernel/               # paths, config, runtime, wiring, process, io, logging, redaction
pabp_slices/               # fitur domain: engine, session, turn, mcp, tools, approval, agent, commands, tui
fixtures/             # fixture protokol/config offline
scripts/              # check.sh, loc_guard.py, parity_check.py, smoke_live.py
tests/                # unit/integration offline (unittest stdlib)
docs/                 # arsitektur, migration map, hardening, parity, final report
```

Semua file produksi dijaga **≤ 400 LOC** oleh `scripts/loc_guard.py`.

## Prasyarat

- PiG (SDK Python PiG 1.9.x tersedia oleh host).
- Python 3.11+ (tanpa dependency eksternal runtime, hanya stdlib).
- Antigravity CLI `agy` terpasang dan terautentikasi (untuk pemakaian nyata; test offline memakai fake).

## Instalasi

Validasi lokal:

```bash
pig install "$PWD" --validate-only --json
```

Instal ke PiG:

```bash
pig install "$PWD"
```

Restart/reload PiG sesuai kebutuhan host agar extension `pig-agy-bridge` aktif.

## Konfigurasi

Config utama: `~/.pi/agent/antigravity-bridge/config.json` (mengikuti `PI_CODING_AGENT_DIR` /
`AGY_BRIDGE_DIR`). `readOnly` bersifat **fail-closed**: nilai tidak valid kembali ke `true`.

Environment override yang umum:

| Env | Keterangan |
|---|---|
| `PI_AGY_PROVIDER_ID` / `AGY_PROVIDER_ID` | Override provider ID (default `antigravity`) |
| `AGY_BIN` | Path binary untuk profil default (jika kosong, pakai `agy` dari `PATH`) |
| `AGY_PROFILE` | Kunci profil dari environment; unset agar `/agy change` bisa mengganti profil |
| `AGY_ENGINE` | `acp` (default) atau `stream-json` |
| `AGY_MODE` | `accept-edits` atau `plan` |
| `AGY_DEFAULT_MODEL` / `AGY_DEFAULT_THINKING` | Model & thinking tier default |
| `AGY_SKIP_PERMISSIONS` | `1/true` skip permission (tidak berlaku di plan mode) |
| `AGY_READONLY` | `0/false/off` mematikan read-only; selain itu fail-closed |
| `AGY_BRIDGE_TOOLS` | `all`, `mcp`, `codemode`, `none` |
| `AGY_ASK_TOOL`, `AGY_WEB_TOOLS`, `AGY_BACKGROUND_WATCH` | Toggle fitur |
| `AGY_TURN_TIMEOUT_MIN`, `AGY_INACTIVITY_TIMEOUT_MIN` | Batas waktu turn/inaktivitas (maks 1440 menit) |
| `AGY_APPROVALS`, `AGY_APPROVALS_MODE` | Mode gate (`auto`/`shadow`/`dedicated`/`off`) dan aksi (`ask`/`allow`/`deny`) |
| `AGY_USAGE_ESTIMATE` | `estimate`, `direct`, `off` |
| `AGY_ACP_SESSION_TIMEOUT_MS` | Timeout sesi ACP (1000–300000 ms) |
| `AGY_ACP_DIGEST_MAX_CHARS` | Batas digest history (4000–120000) |
| `AGY_ACP_LEAN_AGENT_OPT_IN` | Aktifkan lean agent opt-in |

Daftar lengkap env, validasi, dan warning bisa dilihat lewat `/agy doctor` dan `docs/hardening.md`.

## Pemakaian command

```text
/agy                       # status singkat
/agy status | doctor | auth | clear | stop
/agy bridge <all|mcp|codemode|none>
/agy tools <on|off|...>
/agy web <on|off>
/agy ask <on|off>
/agy engine <acp|stream-json>
/agy change <profile>
/agy model <id>
/agy thinking <low|medium|high|xhigh>
/agy timeout <minutes>
/agy mode <accept-edits|plan>
/agy digest <on|off> | handoff <digest|sync>
/agy background <on|off> | readonly <on|off>
/agy skip-permissions <on|off> | lean <on|off>
/agy usage | quota
/agy artifacts [list|open|browser] [conversation-id]
/agy tasks [list|tail|browser] [conversation-id]
/agy-stop [prefix]
```

## Development & test

```bash
# semua test + LOC guard + validasi pig
bash scripts/check.sh

# unit test saja
python3 -m unittest discover -s tests -p 'test_*.py' -q

# LOC guard
python3 scripts/loc_guard.py

# parity check terhadap source TS (default /tmp/pig-agy-bridge)
python3 scripts/parity_check.py /tmp/pig-agy-bridge
```

Status saat ini: **182 test OK**, LOC guard OK (104 file), `pig validate` OK, parity **24/24 cocok**.
Live smoke test hanya berjalan opt-in dengan `AGY_LIVE_SMOKE=1`.

## Dokumentasi

- `docs/adr-0001-architecture.md` — keputusan arsitektur kernel + slices.
- `docs/migration-map.md` — pemetaan 71 file TS ke slice Python.
- `docs/hardening.md` — audit keamanan, filesystem, proses, dan redaksi.
- `docs/parity.md` & `docs/parity-report.json` — hasil parity check.
- `docs/final-report.md` — ringkasan akhir migrasi dan verifikasi.

## Lisensi

Lihat `LICENSE`.
