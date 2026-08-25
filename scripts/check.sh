#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ -z "${PYTHON_BIN:-}" ]]; then
  HERMES_BIN="$(command -v hermes)"
  HERMES_REAL="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$HERMES_BIN")"
  PYTHON_BIN="$(dirname "$HERMES_REAL")/python"
fi

"$PYTHON_BIN" -m unittest discover -s tests -v
"$PYTHON_BIN" -m compileall -q dashboard/api
node --check desktop/plugin.js
"$PYTHON_BIN" scripts/verify_package.py
hermes plugins doctor . --ci
