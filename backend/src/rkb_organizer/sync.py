"""Import + sync orchestration (P4; design §6, R-SYNC-1/2/7/8, R-SAFE-1..5, R-IMP).

preview(): read (temp copy) → plan → return it with a token. Writes nothing.
commit(token): the design §6 sequence
  1 process check  2 compat check  3 re-plan; token must match
  4 backup  5 one transaction  6 verify (re-read: plan is a no-op, foreign
  data unchanged)  7 on failure auto-restore  8 save graph, snapshot, log, prune.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import asdict, dataclass, field, is_dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .config import Paths, load_settings
from .domain.apply import apply_plan, next_snapshot
from .domain.graph import Graph
from .domain.graph_io import GraphFile
from .domain.importer import propose_graph
from .domain.planner import DeleteChoice, NameChoice, Plan, compute_plan
from .domain.snapshot import DEFAULT_TAXONOMY, Snapshot, append_log
from .rb.adapter import PLAYLIST_XML, other_tables_digest, read_live_state
from .rb.key import ResolvedKey
from .rb.library import resolve_library_key
from .rb.models import LibraryState
from .rb.playlist_xml import hex_id, listed, write_changes
from .rb.writer import LibraryWriter
from .safety import backup as bk
from .safety import compat
from .safety.process import library_busy

log = logging.getLogger(__name__)
KEEP_BACKUPS = 20


class SyncError(RuntimeError):
    pass


class SyncAborted(SyncError):
    """Refused before anything was written."""


class SyncFailed(SyncError):
    """Something went wrong after writing began; the library was restored."""


@dataclass
class SyncOptions:
    name_choices: dict[str, NameChoice] = field(default_factory=dict)
    delete_choices: dict[str, DeleteChoice] = field(default_factory=dict)
    source_group_id: str | None = None   # None → the group named "Genre", if not managed
    delete_source_group: bool = False
    genre_comments: bool | None = None   # None → settings.json (R-SYNC-11)
    genre_playlists: bool | None = None  # None → settings.json (R-SYNC-12)
    playlist_folders: dict[str, str] | None = None


@dataclass
class Preview:
    plan: Plan
    token: str
    graph: Graph
    state: LibraryState
    compat: compat.CompatStatus
    busy: bool

    @property
    def can_commit(self) -> bool:
        return self.compat.writable and not self.busy and not self.plan.blocked and not self.plan.is_noop


@dataclass
class SyncResult:
    result: str            # OK | NOOP
    plan: Plan
    backup: Path | None
    log_entry: dict


# --- helpers -----------------------------------------------------------------

def _jsonable(x):
    if is_dataclass(x):
        return {k: _jsonable(v) for k, v in asdict(x).items()}
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set, frozenset)):
        items = [_jsonable(v) for v in x]
        return sorted(items, key=repr) if isinstance(x, (set, frozenset)) else items
    if isinstance(x, Path):
        return str(x)
    return x


def plan_token(plan: Plan) -> str:
    """Identifies a plan by everything it would do, so a changed library is caught."""
    body = repr((_jsonable(plan.db_ops()), sorted(plan.graph_renames.items()),
                 _jsonable(plan.conflicts)))
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def _source_group(state: LibraryState, graph: Graph, opts: SyncOptions) -> str | None:
    if opts.source_group_id:
        return opts.source_group_id
    g = state.group_by_name("Genre")
    if g and g.id not in graph.managed_groups.values():
        return g.id
    return None


def load_graph_file(paths: Paths) -> GraphFile:
    if not paths.graph_file.is_file():
        raise SyncAborted(f"no taxonomy yet at {paths.graph_file}; run the import first")
    return GraphFile.load(paths.graph_file)


def _foreign_view(state: LibraryState, owned: set[str]) -> tuple:
    tags = {k: v for k, v in state.tags.items() if k not in owned}
    groups = {k: v for k, v in state.groups.items() if k not in owned}
    links = {t: frozenset(i for i in ids if i in tags) for t, ids in state.links.items()}
    return tags, groups, {t: ids for t, ids in links.items() if ids}


def _pinned(paths: Paths, opts: SyncOptions) -> SyncOptions:
    """Fill the settings in from settings.json, so a plan and its verification agree."""
    st = load_settings(paths)
    return replace(
        opts,
        genre_comments=st["genre_comments"] if opts.genre_comments is None else opts.genre_comments,
        genre_playlists=st["genre_playlists"] if opts.genre_playlists is None else opts.genre_playlists,
        playlist_folders=(st["playlist_folders"] if opts.playlist_folders is None
                          else opts.playlist_folders))


def _plan_settings(paths: Paths, opts: SyncOptions) -> dict:
    o = _pinned(paths, opts)
    return {"genre_comments": o.genre_comments, "genre_playlists": o.genre_playlists,
            "playlist_folders": o.playlist_folders}


def _plan_for(paths: Paths, key: ResolvedKey, opts: SyncOptions,
              gf: GraphFile, snap: Snapshot) -> tuple[Plan, LibraryState]:
    state = read_live_state(paths.library_dir, key)
    src = _source_group(state, gf.graph, opts)
    plan = compute_plan(gf.graph, state, snap.get(DEFAULT_TAXONOMY),
                        name_choices=opts.name_choices, delete_choices=opts.delete_choices,
                        source_group_id=src, delete_source_group=opts.delete_source_group,
                        **_plan_settings(paths, opts))
    return plan, state


def playlist_folder_choices(paths: Paths) -> dict:
    """R-SYNC-12: the top genres, and every playlist folder in rekordbox
    (with its path) that one could go into."""
    from .rb.models import PL_FOLDER

    gf = load_graph_file(paths)
    snap = Snapshot.load(paths.snapshot_file).get(DEFAULT_TAXONOMY)
    ours = {e.id for e in snap.playlists.values() if e.id}
    state = read_live_state(paths.library_dir, resolve_library_key(paths.library_dir))
    pls = state.playlists

    def path(pid: str) -> list[str]:
        out, seen = [], set()
        while pid in pls and pid not in seen:
            seen.add(pid)
            out.append(pls[pid].name)
            pid = pls[pid].parent_id
        return out[::-1]

    folders = [{"id": p.id, "name": p.name, "path": " › ".join(path(p.id))}
               for p in pls.values() if p.attribute == PL_FOLDER and p.id not in ours]
    roots = sorted((n for n in gf.graph.nodes.values() if not n.parents), key=lambda n: n.name.casefold())
    return {"roots": [{"key": n.key, "name": n.name} for n in roots],
            "folders": sorted(folders, key=lambda f: f["path"].casefold())}


# --- import (R-IMP) ------------------------------------------------------------

def propose_import(paths: Paths) -> tuple[Graph, str | None]:
    key = resolve_library_key(paths.library_dir)
    return propose_graph(read_live_state(paths.library_dir, key))


def save_import(paths: Paths, graph: Graph, overwrite: bool = False) -> Path:
    if paths.graph_file.exists() and not overwrite:
        raise SyncAborted(f"{paths.graph_file} already exists")
    graph.validate()
    return GraphFile.new(graph).save(paths.graph_file)


# --- preview / commit ----------------------------------------------------------

def preview(paths: Paths, opts: SyncOptions | None = None, *,
            busy: Callable[[], bool] = library_busy,
            apps: dict[str, Path] = compat.APPS) -> Preview:
    opts = opts or SyncOptions()
    gf = load_graph_file(paths)
    snap = Snapshot.load(paths.snapshot_file)
    key = resolve_library_key(paths.library_dir)
    plan, state = _plan_for(paths, key, opts, gf, snap)
    st = compat.check(paths.library_dir, paths.compat_baseline, apps)
    return Preview(plan, plan_token(plan), gf.graph, state, st, busy())


def commit(paths: Paths, token: str, opts: SyncOptions | None = None, *,
           busy: Callable[[], bool] = library_busy,
           apps: dict[str, Path] = compat.APPS,
           keep_backups: int = KEEP_BACKUPS,
           now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> SyncResult:
    opts = opts or SyncOptions()
    # read the setting once, so plan and verification agree even if it's toggled meanwhile
    opts = _pinned(paths, opts)
    entry: dict = {"ts": now().isoformat(), "result": "ABORTED", "backup": None}

    def abort(msg: str) -> SyncAborted:
        entry["error"] = msg
        append_log(paths.sync_log, entry)
        return SyncAborted(msg)

    # 1. process check
    if busy():
        raise abort("rekordbox is running; quit it first")
    # 2. compatibility
    st = compat.check(paths.library_dir, paths.compat_baseline, apps)
    entry["fingerprint"] = st.fingerprint.comparable()
    if not st.writable:
        raise abort(f"read-only: {st.reason}")
    # 3. re-plan and compare with what the owner saw
    gf = load_graph_file(paths)
    snap = Snapshot.load(paths.snapshot_file)
    key = resolve_library_key(paths.library_dir)
    plan, before = _plan_for(paths, key, opts, gf, snap)
    entry["plan_summary"] = plan.summary()
    if plan_token(plan) != token:
        raise abort("the library or taxonomy changed since the preview; preview again")
    if plan.blocked:
        raise abort(f"{len(plan.conflicts)} unresolved conflict(s)")
    entry["warnings"] = _warnings(plan)
    if plan.is_noop:
        entry["result"] = "NOOP"
        append_log(paths.sync_log, entry)
        return SyncResult("NOOP", plan, None, entry)

    # 4. backup
    backup = bk.create_backup(paths.library_dir, paths.backups_dir, key, label="sync")
    entry["backup"] = str(backup.path)
    _stash_app_files(paths, backup.path)
    if busy():
        raise abort("rekordbox started during the backup; nothing was written")
    comment_tracks = frozenset(c.track for c in plan.comments)
    foreign_digest = other_tables_digest(paths.library_dir, key, comment_tracks,
                                         _playlist_rows(plan.owned_ids))

    # 5–6. write in one transaction (+ masterPlaylists6.xml), then verify
    owned = set(plan.owned_ids)
    try:
        pl_ids: dict[str, str] = {}
        with LibraryWriter.session(paths.library_dir / "master.db", key, owned) as w:
            new_graph = apply_plan(plan, w, gf.graph, pl_ids)
        write_changes(paths.library_dir / PLAYLIST_XML, w.xml_changes)
        new_snap = next_snapshot(plan, new_graph, now(), pl_ids)
        verify_sync(paths, key, new_graph, new_snap, opts, before, owned, foreign_digest,
                    comment_tracks)
    except Exception as exc:
        # 7. put the backup back
        entry["result"] = "FAILED"
        entry["error"] = f"{type(exc).__name__}: {exc}"
        try:
            pre = bk.restore_backup(backup, paths.library_dir, paths.backups_dir, key,
                                    busy=lambda: False)
            entry["restored_from"] = str(backup.path)
            entry["pre_restore"] = str(pre.path)
        except Exception as rexc:  # pragma: no cover - surfaced to the owner
            entry["restore_error"] = f"{type(rexc).__name__}: {rexc}"
        append_log(paths.sync_log, entry)
        raise SyncFailed(entry["error"]) from exc

    # 8. persist
    # Graph first: it holds the new tag IDs. Both writes are atomic.
    gf.graph = new_graph
    gf.save()
    snap.put(new_snap, DEFAULT_TAXONOMY)
    snap.save(paths.snapshot_file)
    entry["result"] = "OK"
    append_log(paths.sync_log, entry)
    bk.prune_backups(paths.backups_dir, keep_backups)
    return SyncResult("OK", plan, backup.path, entry)


def _warnings(plan: Plan) -> list[str]:
    out = list(plan.warnings)
    for r in plan.implied_readds:
        out.append(f"track {r.track}: {r.node} removed but implied by {', '.join(r.implied_by)}; re-added")
    for u in plan.unknown_tags:
        out.append(f"unknown genre '{u.name}' in level {u.level} (left alone)")
    return out


def verify_sync(paths: Paths, key: ResolvedKey, graph: Graph, snap, opts: SyncOptions,
                before: LibraryState, owned: set[str], foreign_digest: str,
                comment_tracks: frozenset[str] = frozenset()) -> None:
    """R-SAFE-5: desired state reached and foreign data unchanged."""
    after = read_live_state(paths.library_dir, key)
    src = _source_group(after, graph, opts)
    again = compute_plan(graph, after, snap, source_group_id=src, **_plan_settings(paths, opts))
    if not again.is_noop:
        raise SyncError(f"desired state not reached: {again.summary()}")
    created = {t for t in after.tags if t not in before.tags} | \
              {g for g in after.groups if g not in before.groups}
    mine = owned | created
    if _foreign_view(before, mine) != _foreign_view(after, mine):
        raise SyncError("foreign My Tag rows changed")
    if other_tables_digest(paths.library_dir, key, comment_tracks,
                           _playlist_rows(owned)) != foreign_digest:
        raise SyncError("tables outside My Tag changed")
    _verify_playlist_xml(paths, snap, before, after)


def _playlist_rows(owned) -> frozenset[str]:
    return frozenset(o[3:] for o in owned if o.startswith("pl:"))


def _verify_playlist_xml(paths: Paths, snap, before: LibraryState, after: LibraryState) -> None:
    """masterPlaylists6.xml lists every genre playlist the app has, with the
    right parent and type, and none it removed (R-SYNC-12)."""
    xml_path = paths.library_dir / PLAYLIST_XML
    if not xml_path.is_file():
        return
    have = listed(xml_path.read_text(encoding="utf-8"))
    ours = {e.id for e in snap.playlists.values() if e.id}
    for pid in ours:
        row = after.playlists.get(pid)
        if row is None:
            raise SyncError(f"genre playlist {pid} missing after the sync")
        if have.get(hex_id(pid)) != (hex_id(row.parent_id), row.attribute):
            raise SyncError(f"masterPlaylists6.xml does not list genre playlist {pid} correctly")
    for pid in before.playlists.keys() - after.playlists.keys():
        if hex_id(pid) in have:
            raise SyncError(f"masterPlaylists6.xml still lists removed playlist {pid}")


# --- restore (R-SAFE-6, design §6 "Restore") -----------------------------------

APP_FILES = ("genres.yaml", "snapshot.json")


def _app_file(paths: Paths, name: str) -> Path:
    return paths.graph_file if name == "genres.yaml" else paths.snapshot_file


def _stash_app_files(paths: Paths, dest: Path) -> None:
    """Keep the pre-sync graph and snapshot with the database backup, so a
    restore puts all three back together."""
    import shutil

    for name in APP_FILES:
        src = _app_file(paths, name)
        if src.is_file():
            shutil.copy2(src, dest / name)


def restore_sync_backup(paths: Paths, backup_path: Path, *,
                        busy: Callable[[], bool] = library_busy) -> Path:
    """Restore the database and the app files from a sync backup. Returns the
    pre-restore folder, which holds everything that was replaced."""
    import os
    import shutil

    if busy():
        raise SyncAborted("rekordbox is running; quit it before restoring")
    if not (backup_path / bk.MANIFEST).is_file():
        raise SyncAborted(f"backup {backup_path.name} not found (pruned?)")
    if not bk.is_inside(backup_path, paths.backups_dir):
        raise SyncAborted("backup is not in this app's backups folder")
    key = resolve_library_key(paths.library_dir)
    info = bk.load_backup(backup_path)
    pre = bk.restore_backup(info, paths.library_dir, paths.backups_dir, key, busy=busy)
    for name in APP_FILES:
        cur = _app_file(paths, name)
        if cur.is_file():
            shutil.copy2(cur, pre.path / name)
        saved = backup_path / name
        if saved.is_file():
            cur.parent.mkdir(parents=True, exist_ok=True)
            tmp = cur.with_name(f".{cur.name}.restore")
            shutil.copy2(saved, tmp)
            os.replace(tmp, cur)
        elif name == "snapshot.json":
            cur.unlink(missing_ok=True)   # backup predates the first sync
    append_log(paths.sync_log, {"ts": datetime.now(timezone.utc).isoformat(), "result": "RESTORED",
                                "backup": str(backup_path), "pre_restore": str(pre.path)})
    return pre.path
