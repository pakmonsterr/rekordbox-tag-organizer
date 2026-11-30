#!/usr/bin/env bash
# Gate P6: run the full app against a FRESH COPY of the library fixture.
# Your real rekordbox library is never opened. Usage: scripts/try_ui.sh [port]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${1:-47840}"
WORK="$(mktemp -d -t rkb-try)"
(cd "$ROOT/frontend" && [ -f dist/index.html ] || npm run build)
echo "library copy + data: $WORK"
echo "open http://127.0.0.1:$PORT"
cd "$ROOT/backend" && exec uv run python scripts/e2e_server.py "$WORK" "$PORT" --approve
