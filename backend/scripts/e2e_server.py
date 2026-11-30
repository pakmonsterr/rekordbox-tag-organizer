"""Serve the app against a throwaway COPY of the library fixture (Playwright, Gate P6).

Usage: uv run python scripts/e2e_server.py <work_dir> <port> [--approve]
Copies fixtures/live-copy/latest/master.db* into <work_dir>/lib, uses
<work_dir>/data as the data dir, optionally approves the compat baseline,
then serves the built UI + API on 127.0.0.1:<port>. Never touches the live library.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from rkb_organizer.config import PIONEER_DIR, Paths, is_inside
from rkb_organizer.safety import compat
from rkb_organizer.server import build_server

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "fixtures" / "live-copy" / "latest"


def main() -> None:
    work, port = Path(sys.argv[1]).resolve(), int(sys.argv[2])
    if is_inside(work, PIONEER_DIR):
        sys.exit("refusing: work dir inside ~/Library/Pioneer")
    lib, data = work / "lib", work / "data"
    if not (lib / "master.db").is_file():
        lib.mkdir(parents=True, exist_ok=True)
        for f in FIXTURE.iterdir():
            if f.name.startswith("master.db"):
                shutil.copy2(f, lib / f.name)
    paths = Paths(lib, data)
    if "--approve" in sys.argv and not paths.compat_baseline.exists():
        compat.approve(compat.take_fingerprint(lib), paths.compat_baseline)
    print(f"e2e server: library copy {lib}, data {data}", flush=True)
    build_server("127.0.0.1", port, paths=paths).run()


if __name__ == "__main__":
    main()
