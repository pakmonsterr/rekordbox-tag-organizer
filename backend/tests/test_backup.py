"""P2.2 backup / verify / restore on fixture copies."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from rkb_organizer.config import PIONEER_DIR
from rkb_organizer.rb.writer import LibraryWriter
from rkb_organizer.safety import backup as bk

from .dbutil import KEY, one


def _hashes(d: Path) -> dict[str, str]:
    return {
        f.name: hashlib.sha256(f.read_bytes()).hexdigest()
        for f in d.iterdir()
        if f.name.startswith("master.db")
    }


def test_backup_copies_and_verifies(live_copy: Path, tmp_path: Path):
    lib = live_copy.parent
    before = _hashes(lib)
    info = bk.create_backup(lib, tmp_path / "backups", KEY, label="pre-sync")
    assert set(info.files) == set(before)
    assert info.files == before  # exact copies
    assert info.counts["djmdContent"] == 967 and info.counts["djmdSongMyTag"] >= 185
    assert _hashes(lib) == before  # source untouched
    assert (info.path / "manifest.json").is_file()
    assert bk.list_backups(tmp_path / "backups")[0].path == info.path


def test_verify_detects_tampering(live_copy: Path, tmp_path: Path):
    info = bk.create_backup(live_copy.parent, tmp_path / "b", KEY)
    with (info.path / "master.db").open("r+b") as f:
        f.seek(5000)
        f.write(b"\x00" * 64)
    with pytest.raises(bk.BackupError):
        bk.verify_backup(info, KEY)


def test_refuses_backup_inside_pioneer(live_copy: Path):
    with pytest.raises(bk.BackupError):
        bk.create_backup(live_copy.parent, PIONEER_DIR / "rkb-should-not-exist", KEY)
    assert not (PIONEER_DIR / "rkb-should-not-exist").exists()


def test_restore_after_change_returns_exact_bytes(live_copy: Path, tmp_path: Path):
    lib = live_copy.parent
    root = tmp_path / "backups"
    info = bk.create_backup(lib, root, KEY)

    with LibraryWriter.session(live_copy, KEY) as w:  # simulate a sync
        g = w.create_group("ZZ change")
    assert one(live_copy, "SELECT Name FROM djmdMyTag WHERE ID = ?", (g,)) == ("ZZ change",)
    changed = _hashes(lib)

    pre = bk.restore_backup(info, lib, root, KEY, busy=lambda: False)
    assert _hashes(lib) == info.files
    assert one(live_copy, "SELECT Name FROM djmdMyTag WHERE ID = ?", (g,)) is None
    # what was there before the restore is preserved, not deleted
    assert pre.files == changed
    assert not any(p.name.startswith(".rkb-restore-") for p in lib.iterdir())


def test_restore_never_leaves_stale_wal(live_copy: Path, tmp_path: Path):
    """Backup taken from a cleanly-closed library (master.db only); current
    library has a -wal. After restore no -wal/-shm may remain."""
    clean = tmp_path / "clean"
    clean.mkdir()
    with LibraryWriter.session(live_copy, KEY):  # rw open+close checkpoints the WAL
        pass
    (clean / "master.db").write_bytes(live_copy.read_bytes())
    info = bk.create_backup(clean, tmp_path / "b", KEY)
    assert set(info.files) == {"master.db"}

    lib = tmp_path / "lib2"
    lib.mkdir()
    (lib / "master.db").write_bytes(live_copy.read_bytes())
    (lib / "master.db-wal").write_bytes(b"stale wal")
    (lib / "master.db-shm").write_bytes(b"stale shm")

    pre = bk.restore_backup(info, lib, tmp_path / "b", KEY, busy=lambda: False)
    assert sorted(p.name for p in lib.iterdir()) == ["master.db"]
    assert set(pre.files) == {"master.db", "master.db-wal", "master.db-shm"}


def test_restore_refuses_while_rekordbox_runs(live_copy: Path, tmp_path: Path):
    info = bk.create_backup(live_copy.parent, tmp_path / "b", KEY)
    before = _hashes(live_copy.parent)
    with pytest.raises(bk.BackupError, match="running"):
        bk.restore_backup(info, live_copy.parent, tmp_path / "b", KEY, busy=lambda: True)
    assert _hashes(live_copy.parent) == before


def test_prune_keeps_newest_and_pre_restore(live_copy: Path, tmp_path: Path):
    root = tmp_path / "b"
    made = [bk.create_backup(live_copy.parent, root, KEY) for _ in range(4)]
    pre = bk.restore_backup(made[-1], live_copy.parent, root, KEY, busy=lambda: False)
    removed = bk.prune_backups(root, keep=2)
    assert removed == [made[0].path, made[1].path]
    left = {b.path for b in bk.list_backups(root)}
    assert left == {made[2].path, made[3].path, pre.path}
