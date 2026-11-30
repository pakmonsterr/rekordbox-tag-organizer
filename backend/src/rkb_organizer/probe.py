"""P2.3 probe: the minimal live write round-trip used in P2.4.

write   -> refuse if rekordbox runs, back up, create group "ZZ Test" with tag
           "ZZ Probe" linked to one chosen track, record IDs in probe.json
cleanup -> refuse if rekordbox runs, back up, soft-delete the probe tag (+link)
           and group; only rows recorded in probe.json may be touched
restore -> put the pre-write backup back (hard undo)

Every function takes `busy` so tests can run the cycle on copies.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from .config import Paths
from .rb.adapter import read_live_state
from .rb.library import resolve_library_key
from .rb.models import Track
from .rb.writer import LibraryWriter
from .safety import backup as bk
from .safety.process import library_busy

GROUP_NAME = "ZZ Test"
TAG_NAME = "ZZ Probe"


class ProbeError(RuntimeError):
    pass


@dataclass
class ProbeRecord:
    group_id: str
    tag_id: str
    link_id: str | None
    track_id: str
    track_title: str | None
    backup_before_write: str
    backup_before_cleanup: str | None = None
    cleaned_up: bool = False


def _record_path(paths: Paths) -> Path:
    return paths.data_dir / "probe.json"


def load_record(paths: Paths) -> ProbeRecord | None:
    p = _record_path(paths)
    return ProbeRecord(**json.loads(p.read_text())) if p.is_file() else None


def _save_record(paths: Paths, rec: ProbeRecord) -> None:
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    tmp = _record_path(paths).with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(rec), indent=2))
    tmp.replace(_record_path(paths))


def find_tracks(paths: Paths, query: str, limit: int = 15) -> list[Track]:
    key = resolve_library_key(paths.library_dir)
    state = read_live_state(paths.library_dir, key)
    q = query.lower()
    hits = [t for t in state.tracks.values() if q in (t.title or "").lower()]
    return sorted(hits, key=lambda t: (t.title or "").lower())[:limit]


def write(paths: Paths, track_id: str, busy: Callable[[], bool] = library_busy) -> ProbeRecord:
    existing = load_record(paths)
    if existing and not existing.cleaned_up:
        raise ProbeError("a probe is already written; run cleanup or restore first")
    if busy():
        raise ProbeError("rekordbox is running; quit it first")
    key = resolve_library_key(paths.library_dir)
    state = read_live_state(paths.library_dir, key)
    if track_id not in state.tracks:
        raise ProbeError(f"track {track_id} not found")
    if state.group_by_name(GROUP_NAME):
        raise ProbeError(f"a '{GROUP_NAME}' group already exists in the library")

    backup = bk.create_backup(paths.library_dir, paths.backups_dir, key, label="probe-write")
    if busy():  # re-check right before opening for write
        raise ProbeError("rekordbox started during backup; aborting")
    db = paths.library_dir / "master.db"
    with LibraryWriter.session(db, key, owned_ids=set()) as w:
        gid = w.create_group(GROUP_NAME, seq=max((g.seq or 0) for g in state.groups.values()) + 1)
        tid = w.create_tag(TAG_NAME, gid, seq=1)
        lid = w.add_link(track_id, tid)
    rec = ProbeRecord(gid, tid, lid, track_id, state.tracks[track_id].title, str(backup.path))
    _save_record(paths, rec)
    return rec


def verify(paths: Paths) -> dict[str, bool]:
    """What the library currently says about the probe rows (via temp copy)."""
    rec = load_record(paths)
    if rec is None:
        raise ProbeError("no probe recorded")
    key = resolve_library_key(paths.library_dir)
    state = read_live_state(paths.library_dir, key)
    return {
        "group_present": rec.group_id in state.groups,
        "tag_present": rec.tag_id in state.tags,
        "track_linked": rec.tag_id in state.links.get(rec.track_id, set()),
    }


def cleanup(paths: Paths, busy: Callable[[], bool] = library_busy) -> ProbeRecord:
    rec = load_record(paths)
    if rec is None or rec.cleaned_up:
        raise ProbeError("no active probe to clean up")
    if busy():
        raise ProbeError("rekordbox is running; quit it first")
    key = resolve_library_key(paths.library_dir)
    backup = bk.create_backup(paths.library_dir, paths.backups_dir, key, label="probe-cleanup")
    if busy():
        raise ProbeError("rekordbox started during backup; aborting")
    with LibraryWriter.session(
        paths.library_dir / "master.db", key, owned_ids={rec.group_id, rec.tag_id}
    ) as w:
        w.delete_tag(rec.tag_id)
        w.delete_group(rec.group_id)
    rec.backup_before_cleanup = str(backup.path)
    rec.cleaned_up = True
    _save_record(paths, rec)
    return rec


def restore(paths: Paths, busy: Callable[[], bool] = library_busy) -> Path:
    rec = load_record(paths)
    if rec is None:
        raise ProbeError("no probe recorded")
    key = resolve_library_key(paths.library_dir)
    info = bk.load_backup(Path(rec.backup_before_write))
    pre = bk.restore_backup(info, paths.library_dir, paths.backups_dir, key, busy=busy)
    _record_path(paths).rename(_record_path(paths).with_suffix(".restored.json"))
    return pre.path
