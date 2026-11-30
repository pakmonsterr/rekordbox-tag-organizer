from __future__ import annotations

import shutil
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
LIVE_COPY = REPO_ROOT / "fixtures" / "live-copy" / "latest"


@pytest.fixture
def live_copy(tmp_path: Path) -> Path:
    """A fresh, per-test copy of the latest library snapshot.

    Skips if no snapshot exists (run scripts/snapshot_db.sh first).
    Never points at the live library.
    """
    src = LIVE_COPY
    if not (src / "master.db").is_file():
        pytest.skip("no library snapshot; run scripts/snapshot_db.sh")
    dst = tmp_path / "lib"
    dst.mkdir()
    for f in src.iterdir():
        if f.name.startswith("master.db"):
            shutil.copy2(f, dst / f.name)
    return dst / "master.db"
