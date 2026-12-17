# Parity check: TS vs Python

`scripts/parity_check.py [ts_repo_dir] [report_path]` membandingkan konstanta protokol,
default config, daftar tool/gate, dan skenario inti port Python terhadap source TS
(`src/**/*.ts`). Hasil terbaru tersimpan di `docs/parity-report.json`.

## Cakupan (24 pemeriksaan)
- Frame protocol: `HISTORY_URI`, `OUTBOUND_FRAME_BUDGET_BYTES`, `FRAME_MARGIN_BYTES`.
- Approval/gate: `HOOK_GROUP`, `GATE_GROUP_PREFIX`, `GATED_AGY_TOOLS`, `GATE_MARKER`,
  `KNOWN_GATE_PACKAGES`, dan pemetaan `mapNativeToShadow(run_command)`.
- Background watch: poll 5 dtk, quiet 30 dtk, cap 30 menit.
- Web tools: prefix agent, query chars, output cap, deadline.
- Skills/lean/sysprompt: nama tool `activate_skill`, `pi-bridge-lean`, prefix agent sistem,
  `DIRECT_TOOL_NAMES`, kalimat ringkas `COMPACT_RETURN_SENTENCE`.
- Queue/compaction: `QUEUED_MESSAGES_SEND_IMMEDIATELY`, `COMPACTION_PREEMPT_CAUSE`,
  `DEFAULT_CLOSE_TIMEOUT_MS`.

## Hasil
24/24 match, 0 diff terhadap `/tmp/pig-agy-bridge` (TS commit `342e785`).

## Perbedaan yang disengaja (bukan diff protokol)
- Hook approval Python distage dan dijalankan dengan `python3`; reference TS memakai `node`.
- `activate_skill` di port Python memiliki trust-gate (root skill harus terkonfirmasi dan
  symlink tidak boleh keluar root); TS tidak memilikinya.
- Dialog overlay artifacts/tasks memakai `ctx.custom` bila host mendukung, fallback `ctx.select`.
