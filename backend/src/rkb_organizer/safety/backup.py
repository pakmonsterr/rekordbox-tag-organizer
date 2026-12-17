"""Backup, verify and restore the library (R-SAFE-4/5/6, design §6).

- Backups live in the app data dir, never in ~/Library/Pioneer.
- Each backup holds master.db (+ -wal/-shm if present), masterPlaylists6.xml
  (if present; the sync edits it, R-SYNC-12) and a manifest.json
  with SHA-256 per file and row counts of key tables.
- Verification decrypts a *temporary copy* of the backup (so the backup files
  themselves are never opened) and compares row counts with the source.
- Restore requires rekordbox closed. It first MOVES the current master.db*
  files into a "<ts>-pre-restore" backup (nothing is deleted), then puts the
  backup's files in place. A stale -wal is therefore never left next to a
  restored master.db. masterPlaylists6.xml is swapped the same way, but only
  when the backup holds a copy (older backups don't: the file is left alone).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..config import PIONEER_DIR, is_inside
from ..rb.adapter import LIBRARY_FILES, PLAYLIST_XML, connect, temp_copy
from ..rb.key import ResolvedKey
from .process import library_busy

COUNT_TABLES = ("djmdContent", "djmdMyTag", "djmdSongMyTag", "djmdPlaylist", "djmdSongPlaylist")
MANIFEST = "manifest.json"
PRE_RESTORE_SUFFIX = "-pre-restore"


class BackupError(RuntimeError):
    pass


@dataclass(frozen=True)
class BackupInfo:
    path: Path
    created: str
    files: dict[str, str]  # name -> sha256
    counts: dict[str, int]
    label: str = ""


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def row_counts(library_dir: Path, key: ResolvedKey) -> dict[str, int]:
    """Row counts of COUNT_TABLES, read from a temp copy of `library_dir`."""
    with temp_copy(library_dir) as db:
        conn = connect(db, key, read_only=True)
        try:
            return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in COUNT_TABLES}
        finally:
            conn.close()


def _guard_dest(backups_root: Path) -> None:
    if is_inside(backups_root, PIONEER_DIR):
        raise BackupError(f"refusing to write backups inside {PIONEER_DIR}")


def create_backup(
    library_dir: Path, backups_root: Path, key: ResolvedKey, label: str = ""
) -> BackupInfo:
    _guard_dest(backups_root)
    if not (library_dir / "master.db").is_file():
        raise BackupError(f"{library_dir / 'master.db'} not found")
    source_counts = row_counts(library_dir, key)

    dest = backups_root / (_stamp() + (f"-{label}" if label else ""))
    dest.mkdir(parents=True)
    files: dict[str, str] = {}
    for name in (*LIBRARY_FILES, PLAYLIST_XML):
        src = library_dir / name
        if src.is_file():
            shutil.copy2(src, dest / name)
            files[name] = _sha256(dest / name)
    for f in dest.iterdir():
        f.chmod(0o600)

    info = BackupInfo(dest, datetime.now(timezone.utc).isoformat(), files, source_counts, label)
    verify_backup(info, key)
    (dest / MANIFEST).write_text(json.dumps({**asdict(info), "path": str(dest)}, indent=2))
    return info


def verify_backup(info: BackupInfo, key: ResolvedKey) -> None:
    for name, digest in info.files.items():
        if _sha256(info.path / name) != digest:
            raise BackupError(f"backup file {name} changed or is corrupt")
    try:
        counts = row_counts(info.path, key)
    except Exception as exc:  # decrypt or schema failure
        raise BackupError(f"backup does not open: {exc}") from exc
    if counts != info.counts:
        raise BackupError(f"backup row counts {counts} != source {info.counts}")


def load_backup(path: Path) -> BackupInfo:
    data = json.loads((path / MANIFEST).read_text())
    return BackupInfo(path, data["created"], data["files"], data["counts"], data.get("label", ""))


def list_backups(backups_root: Path) -> list[BackupInfo]:
    if not backups_root.is_dir():
        return []
    out = [load_backup(p) for p in sorted(backups_root.iterdir()) if (p / MANIFEST).is_file()]
    return out


def prune_backups(backups_root: Path, keep: int = 20) -> list[Path]:
    """Delete the oldest normal backups beyond `keep`. Pre-restore backups are kept."""
    _guard_dest(backups_root)
    normal = [b.path for b in list_backups(backups_root) if not b.path.name.endswith(PRE_RESTORE_SUFFIX)]
    doomed = normal[:-keep] if keep > 0 else normal
    for p in doomed:
        shutil.rmtree(p)
    return doomed


def restore_backup(
    info: BackupInfo,
    library_dir: Path,
    backups_root: Path,
    key: ResolvedKey,
    busy: Callable[[], bool] = library_busy,
) -> BackupInfo:
    """Put `info` back in place. Returns the pre-restore backup of what was there."""
    _guard_dest(backups_root)
    if busy():
        raise BackupError("rekordbox is running; quit it before restoring")
    verify_backup(info, key)

    # 1. stage backup files next to the library under temp names
    staged: dict[str, Path] = {}
    for name in info.files:
        tmp = library_dir / f".rkb-restore-{name}"
        shutil.copy2(info.path / name, tmp)
        staged[name] = tmp

    # 2. move every current master.db* file out (preserved, not deleted)
    pre_dir = backups_root / (_stamp() + PRE_RESTORE_SUFFIX)
    pre_dir.mkdir(parents=True)
    pre_files: dict[str, str] = {}
    for name in (*LIBRARY_FILES, *([PLAYLIST_XML] if PLAYLIST_XML in info.files else [])):
        cur = library_dir / name
        if cur.is_file():
            shutil.move(str(cur), pre_dir / name)
            pre_files[name] = _sha256(pre_dir / name)

    # 3. swap staged files into place
    for name, tmp in staged.items():
        os.replace(tmp, library_dir / name)

    for name, digest in info.files.items():
        if _sha256(library_dir / name) != digest:
            raise BackupError(f"restored {name} does not match backup")
    pre = BackupInfo(pre_dir, datetime.now(timezone.utc).isoformat(), pre_files, {}, "pre-restore")
    (pre_dir / MANIFEST).write_text(json.dumps({**asdict(pre), "path": str(pre_dir)}, indent=2))
    return pre
