"""Paths and settings (design §2). Environment variables override defaults,
which is how tests and the P6 fixture mode point the app at copies."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_LIBRARY_DIR = Path.home() / "Library" / "Pioneer" / "rekordbox"
DEFAULT_DATA_DIR = Path.home() / "Library" / "Application Support" / "rkb-organizer"
PIONEER_DIR = Path.home() / "Library" / "Pioneer"


@dataclass(frozen=True)
class Paths:
    library_dir: Path
    data_dir: Path

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def compat_baseline(self) -> Path:
        return self.data_dir / "compat-baseline.json"


def load_paths() -> Paths:
    lib = Path(os.environ.get("RKB_LIBRARY_DIR", DEFAULT_LIBRARY_DIR)).expanduser()
    data = Path(os.environ.get("RKB_DATA_DIR", DEFAULT_DATA_DIR)).expanduser()
    if is_inside(data, PIONEER_DIR):
        raise ValueError(f"data dir must not be inside {PIONEER_DIR}")
    return Paths(lib, data)


def is_inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False
