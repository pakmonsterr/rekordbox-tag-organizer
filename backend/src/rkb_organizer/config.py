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
    graph_override: Path | None = None

    @property
    def graph_file(self) -> Path:
        return self.graph_override or self.data_dir / "genres.yaml"

    @property
    def snapshot_file(self) -> Path:
        return self.data_dir / "snapshot.json"

    @property
    def sync_log(self) -> Path:
        return self.data_dir / "sync-log.jsonl"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def settings_file(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def compat_baseline(self) -> Path:
        return self.data_dir / "compat-baseline.json"


def load_paths() -> Paths:
    lib = Path(os.environ.get("RKB_LIBRARY_DIR", DEFAULT_LIBRARY_DIR)).expanduser()
    data = Path(os.environ.get("RKB_DATA_DIR", DEFAULT_DATA_DIR)).expanduser()
    if is_inside(data, PIONEER_DIR):
        raise ValueError(f"data dir must not be inside {PIONEER_DIR}")
    graph = os.environ.get("RKB_GRAPH_FILE")
    return Paths(lib, data, Path(graph).expanduser() if graph else None)


def is_inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


# --- owner settings (settings.json) -------------------------------------------

DEFAULT_SETTINGS: dict = {
    "genre_comments": False,     # R-SYNC-11
    "genre_playlists": False,    # R-SYNC-12
    "playlist_folders": {},      # top genre key -> djmdPlaylist folder ID (R-SYNC-12)
}


def load_settings(paths: Paths) -> dict:
    """Owner settings; unknown or broken files fall back to the defaults."""
    import json

    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_SETTINGS.items()}
    try:
        d = json.loads(paths.settings_file.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            for k in ("genre_comments", "genre_playlists"):
                if isinstance(d.get(k), bool):
                    out[k] = d[k]
            f = d.get("playlist_folders")
            if isinstance(f, dict):
                out["playlist_folders"] = {str(k): str(v) for k, v in f.items() if v}
    except (OSError, ValueError):
        pass
    return out


def save_settings(paths: Paths, settings: dict) -> dict:
    import json

    from .domain.graph_io import atomic_write_text

    out = {**load_settings(paths), **{k: v for k, v in settings.items() if k in DEFAULT_SETTINGS}}
    atomic_write_text(paths.settings_file, json.dumps(out, indent=1) + "\n")
    return out
