# Baseline Referensi Migrasi

- Repo sumber TS: `/tmp/pig-agy-bridge`
  - Commit baseline: `342e785` ("Refresh Herdr agy quota sidebar on model_select")
  - Versi package: `pig-agy-bridge` `1.23.3-profiles.0`
  - Jumlah file: 71 file TS (`src/**` + `extensions/index.ts`), 22.082 LOC
  - Reproduksi: `git clone https://github.com/djs21/pig-agy-bridge /tmp/pig-agy-bridge && git -C /tmp/pig-agy-bridge checkout 342e785`
- Python SDK PiG: `/home/kominfo/.pig/state/pigsdk/sdk-py-56c370fe6b6106c4/pig_sdk/`
- Docs PiG: `/home/kominfo/.pig/docs/bundle-210a9800c35a6b1c/`
- Extension pembanding: `/home/kominfo/.pig/agent/extensions/observational-memory/`
- Runtime: `pig 1.9.0`, `/usr/bin/python3` 3.14.10
- Target extension: `/home/kominfo/.pig/agent/extensions/pig-agy-bridge`
- SDK TS (peer dependency upstream): `@earendil-works/pi-coding-agent ^1.9.0`
