"""P2.3 full probe cycle on a library copy (RKB paths point at temp dirs)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from rkb_organizer import probe
from rkb_organizer.config import Paths
from rkb_organizer.rb import adapter

from .dbutil import KEY, other_tables_hash, table_hash

FREE = lambda: False  # noqa: E731
BUSY = lambda: True  # noqa: E731


@pytest.fixture
def paths(live_copy: Path, tmp_path: Path) -> Paths:
    return Paths(library_dir=live_copy.parent, data_dir=tmp_path / "data")


def _hashes(d: Path) -> dict[str, str]:
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in d.iterdir() if f.name.startswith("master.db")}


def _a_track(paths: Paths) -> str:
    hits = probe.find_tracks(paths, "")
    assert hits
    return hits[0].id


def test_write_verify_cleanup_cycle(paths: Paths, live_copy: Path):
    track = _a_track(paths)
    tags0 = table_hash(live_copy, "djmdMyTag")
    others0 = other_tables_hash(live_copy)

    rec = probe.write(paths, track, busy=FREE)
    assert probe.verify(paths) == {"group_present": True, "tag_present": True, "track_linked": True}
    assert table_hash(live_copy, "djmdMyTag", {rec.group_id, rec.tag_id}) == tags0
    assert Path(rec.backup_before_write, "manifest.json").is_file()

    with pytest.raises(probe.ProbeError):
        probe.write(paths, track, busy=FREE)  # only one active probe

    probe.cleanup(paths, busy=FREE)
    assert probe.verify(paths) == {"group_present": False, "tag_present": False, "track_linked": False}
    # only the probe rows differ from the original (soft-deleted, not removed)
    assert table_hash(live_copy, "djmdMyTag", {rec.group_id, rec.tag_id}) == tags0
    assert other_tables_hash(live_copy) == others0
    state = adapter.read_state(live_copy, KEY)
    assert state.link_total == 185 and len(state.groups) == 4


def test_restore_is_byte_exact_undo(paths: Paths, live_copy: Path):
    before = _hashes(paths.library_dir)
    probe.write(paths, _a_track(paths), busy=FREE)
    assert _hashes(paths.library_dir) != before
    probe.restore(paths, busy=FREE)
    assert _hashes(paths.library_dir) == before
    assert probe.load_record(paths) is None


def test_refuses_while_busy_and_changes_nothing(paths: Paths, live_copy: Path):
    before = _hashes(paths.library_dir)
    with pytest.raises(probe.ProbeError, match="running"):
        probe.write(paths, _a_track(paths), busy=BUSY)
    assert _hashes(paths.library_dir) == before
    assert not paths.backups_dir.exists()


def test_unknown_track_rejected(paths: Paths):
    with pytest.raises(probe.ProbeError, match="not found"):
        probe.write(paths, "no-such-track", busy=FREE)
