#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
echo "== unittest =="
python3 -m unittest discover -s tests -p 'test_*.py' -q
echo "== LOC guard =="
python3 scripts/loc_guard.py
echo "== pig validate =="
pig install "$PWD" --validate-only --json > /tmp/pig-agy-bridge-validate.json
python3 -c 'import json,sys; d=json.load(open("/tmp/pig-agy-bridge-validate.json")); assert d.get("valid"), d; print("PIG_VALIDATE_OK", d["name"])'
echo "CHECK_OK"
