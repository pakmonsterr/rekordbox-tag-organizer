#!/bin/bash
# Copy the live rekordbox library (master.db + -wal/-shm) into a test fixture.
# Read-only on the source. The copy contains account credentials: it lives
# under fixtures/live-copy/ (gitignored) and must never be committed.
#
# Usage: scripts/snapshot_db.sh [DEST_ROOT]
#   DEST_ROOT defaults to <repo>/fixtures/live-copy
# Env:   RKB_LIBRARY_DIR overrides the source dir (used by tests).

set -euo pipefail

SRC_DIR="${RKB_LIBRARY_DIR:-$HOME/Library/Pioneer/rekordbox}"
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST_ROOT="${1:-$REPO_ROOT/fixtures/live-copy}"
PIONEER_DIR="$HOME/Library/Pioneer"

# Resolve DEST_ROOT to an absolute path WITHOUT creating anything, so the
# Pioneer check runs before any filesystem change. Walk up to the nearest
# existing ancestor and resolve that (handles symlinks and relative paths).
case "$DEST_ROOT" in /*) ;; *) DEST_ROOT="$PWD/$DEST_ROOT" ;; esac
probe="$DEST_ROOT"; rest=""
while [ ! -d "$probe" ]; do
  rest="/$(basename "$probe")$rest"
  probe="$(dirname "$probe")"
done
DEST_ROOT="$(cd "$probe" && pwd -P)$rest"
PIONEER_REAL="$(cd "$PIONEER_DIR" 2>/dev/null && pwd -P || echo "$PIONEER_DIR")"

case "$DEST_ROOT/" in
  "$PIONEER_REAL"/*|"$PIONEER_DIR"/*)
    echo "refusing: destination is inside $PIONEER_DIR" >&2
    exit 2 ;;
esac
mkdir -p "$DEST_ROOT"

if [ ! -f "$SRC_DIR/master.db" ]; then
  echo "error: $SRC_DIR/master.db not found" >&2
  exit 1
fi

STAMP="$(date +%Y%m%dT%H%M%S)"
DEST="$DEST_ROOT/$STAMP"
mkdir -p "$DEST"

for f in master.db master.db-wal master.db-shm; do
  if [ -f "$SRC_DIR/$f" ]; then
    cp -p "$SRC_DIR/$f" "$DEST/$f"
  fi
done
chmod 600 "$DEST"/master.db*

# Stable pointer to the newest snapshot for tests.
ln -sfn "$STAMP" "$DEST_ROOT/latest"

echo "$DEST"
