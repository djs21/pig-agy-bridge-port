# ADR-0001: Arsitektur kernel + slices pig-agy-bridge Python

## Status
Accepted (Phase 0).

## Konteks
Port TS 22.082 LOC (71 file, 5 file besar) harus tetap maintainable di Python dengan batas keras **setiap file produksi <=400 LOC**. Extension pembanding `observational-memory` memakai `extension.py` tipis + `bridge_kernel/` + `bridge_slices/`.

## Keputusan
- Struktur:
  - `extension.py`: `new_extension() -> pig_sdk.Extension` (anotasi wajib), `sys.path` bootstrap, nama Extension `pig-agy-bridge`; <100 LOC; hanya memanggil factory di `bridge_kernel/bootstrap.py`.
  - `bridge_kernel/`: infrastruktur lintas slice tanpa logic domain: `paths.py`, `config/{models,load}.py`, `io.py`, `locks.py`, `logging.py`, `redact.py`, `process.py`, `runtime.py`, `bootstrap.py`.
  - `bridge_slices/`: fitur per domain (models, profile, engine/acp, engine/stream_json, session, turn, mcp, tools, approval, agent, background, artifacts, commands, tui, compat).
  - `fixtures/`: data protokol/config/quota untuk test offline.
  - `tests/`: unit + fake integration; `scripts/check.sh`: test + LOC guard + validasi pig.
- Arah import: `bridge_slices/*` boleh import `bridge_kernel/*` dan stdlib; antar-slice hanya lewat fungsi/tipe publik level modul, tanpa import melingkar; `kernel` tidak boleh import `slices`. `extension.py` merakit semuanya.
- Tidak ada state global mutable domain di level modul; state runtime hidup di objek `Runtime` (`bridge_kernel/runtime.py`) yang dibuat per pemanggilan `new_extension()`.
- File produksi dihitung dari `extension.py`, `bridge_kernel/**/*.py`, `bridge_slices/**/*.py` (exclude `tests/`, `__pycache__`). Gagal jika >400 LOC.
- Test memakai `unittest` stdlib (tanpa dependency eksternal), `tests/helpers.py` menyediakan fake host/context/UI/agy; test live ditandai environment `AGY_LIVE_TEST=1`.
- Penamaan modul snake_case; satu modul satu tanggung jawab; modul besar dipecah sesuai `docs/migration-map.md`.

## Konsekuensi
- Jumlah file lebih banyak, tetapi setiap perubahan terlokalisasi dan AI-navigable.
- Import slice harus dijaga disiplin; tidak ada framework DI, cukup parameter `runtime`/`deps` eksplisit.
- Pemetaan TS -> slice mengikuti `docs/migration-map.md`.
