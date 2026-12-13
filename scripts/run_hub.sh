#!/bin/bash
# Run the hub. Dry-run by default; pass --arm to drive the real arm.
#   scripts/run_hub.sh            # dry-run, HTTPS:8443 if certs/ exists, else HTTP:8080
#   scripts/run_hub.sh --arm      # REAL arm: support it first, stop the so101-follower MCP server
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "No .venv. Create it: uv venv && uv pip install --python .venv/bin/python -r hub/requirements.txt" >&2
  exit 1
fi
if [ ! -f .env ]; then
  echo "warning: no .env (copy .env.example and set HUB_TOKEN); using a one-off token" >&2
fi
exec "$PY" -m hub "$@"
