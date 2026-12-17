"""Read access to the rekordbox library (P1.5). Writes arrive in P2.

Safety rules enforced here (AGENTS.md, research §2b/§3):
- The live library is never opened for reading. `read_live_state` copies
  master.db + -wal/-shm into a private temp dir and reads the copy, because
  even a read connection can checkpoint the WAL into master.db on close.
- Reads always exclude soft-deleted rows (`rb_local_deleted = 1`).
- `agentRegistry` is only queried by an explicit `registry_id`; it holds
  account credentials.

All SQL lives in the module-level constants below so tests can audit it.
"""

from __future__ import annotations

import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import sqlcipher3

from .key import ResolvedKey, is_valid_key_format
from .models import ROOT_PARENT, LibraryState, Playlist, Tag, TagGroup, Track

LIBRARY_FILES = ("master.db", "master.db-wal", "master.db-shm")
# rekordbox keeps a second list of playlists here (research §11). The app
# edits it alongside djmdPlaylist (R-SYNC-12); backups include it.
PLAYLIST_XML = "masterPlaylists6.xml"

SQL_GROUPS = (
    "SELECT ID, Name, Seq FROM djmdMyTag "
    "WHERE ParentID = 'root' AND COALESCE(rb_local_deleted, 0) = 0"
)
SQL_TAGS = (
    "SELECT t.ID, t.Name, t.ParentID, t.Seq FROM djmdMyTag t "
    "JOIN djmdMyTag g ON g.ID = t.ParentID "
    "WHERE t.ParentID <> 'root' "
    "AND COALESCE(t.rb_local_deleted, 0) = 0 AND COALESCE(g.rb_local_deleted, 0) = 0"
)
SQL_LINKS = (
    "SELECT s.ContentID, s.MyTagID FROM djmdSongMyTag s "
    "JOIN djmdMyTag t ON t.ID = s.MyTagID "
    "JOIN djmdContent c ON c.ID = s.ContentID "
    "WHERE COALESCE(s.rb_local_deleted, 0) = 0 "
    "AND COALESCE(t.rb_local_deleted, 0) = 0 AND COALESCE(c.rb_local_deleted, 0) = 0"
)
SQL_TRACKS = (
    "SELECT ID, Title, FolderPath, Commnt FROM djmdContent WHERE COALESCE(rb_local_deleted, 0) = 0"
)
SQL_PLAYLISTS = (
    "SELECT ID, Name, Attribute, ParentID, Seq, SmartList FROM djmdPlaylist "
    "WHERE COALESCE(rb_local_deleted, 0) = 0"
)
SQL_LOCAL_UPDATE_COUNT = "SELECT int_1 FROM agentRegistry WHERE registry_id = 'localUpdateCount'"

ALL_READ_SQL = (SQL_GROUPS, SQL_TAGS, SQL_LINKS, SQL_TRACKS, SQL_PLAYLISTS, SQL_LOCAL_UPDATE_COUNT)


def connect(db_path: Path, key: ResolvedKey, *, read_only: bool) -> sqlcipher3.Connection:
    if not is_valid_key_format(key.value):
        raise ValueError(f"invalid key format ({key.source})")
    mode = "ro" if read_only else "rw"
    conn = sqlcipher3.connect(f"file:{db_path}?mode={mode}", uri=True)
    conn.execute(f"PRAGMA key = '{key.value}'")
    return conn


def read_state(db_path: Path, key: ResolvedKey) -> LibraryState:
    """Read My Tag state from `db_path`, which must be a copy, never the live file."""
    conn = connect(db_path, key, read_only=True)
    try:
        state = LibraryState()
        for id_, name, seq in conn.execute(SQL_GROUPS):
            state.groups[str(id_)] = TagGroup(str(id_), name, seq)
        for id_, name, parent, seq in conn.execute(SQL_TAGS):
            state.tags[str(id_)] = Tag(str(id_), name, str(parent), seq)
        for content_id, tag_id in conn.execute(SQL_LINKS):
            state.links.setdefault(str(content_id), set()).add(str(tag_id))
        for id_, title, path, comment in conn.execute(SQL_TRACKS):
            state.tracks[str(id_)] = Track(str(id_), title, path, comment or "")
        for id_, name, attr, parent, seq, smart in conn.execute(SQL_PLAYLISTS):
            state.playlists[str(id_)] = Playlist(str(id_), name or "", int(attr or 0),
                                                 str(parent or ROOT_PARENT), seq, smart)
        row = conn.execute(SQL_LOCAL_UPDATE_COUNT).fetchone()
        state.local_update_count = int(row[0]) if row and row[0] is not None else 0
        return state
    finally:
        conn.close()


@contextmanager
def temp_copy(library_dir: Path) -> Iterator[Path]:
    """Copy the library files into a private temp dir; yield the copied master.db."""
    if not (library_dir / "master.db").is_file():
        raise FileNotFoundError(library_dir / "master.db")
    with tempfile.TemporaryDirectory(prefix="rkb-read-") as tmp:
        tmp_path = Path(tmp)
        for name in LIBRARY_FILES:
            src = library_dir / name
            if src.is_file():
                shutil.copy2(src, tmp_path / name)
        yield tmp_path / "master.db"


MYTAG_TABLES = ("djmdMyTag", "djmdSongMyTag", "agentRegistry")


# The only djmdContent columns a sync may change, and only on the tracks whose
# comment it rewrites (R-SYNC-11).
CONTENT_COMMENT_COLS = ("Commnt", "rb_local_usn", "updated_at")


def other_tables_digest(library_dir: Path, key: ResolvedKey,
                        comment_tracks: frozenset[str] = frozenset(),
                        playlist_ids: frozenset[str] = frozenset()) -> str:
    """SHA-256 over everything a sync never writes: every table but My Tag and
    agentRegistry, minus the comment columns of `comment_tracks` and the
    app's own djmdPlaylist rows (`playlist_ids`, R-SYNC-12). Read from a
    temp copy. Used to prove a sync left foreign data alone (R-SAFE-5)."""
    import hashlib

    h = hashlib.sha256()
    with temp_copy(library_dir) as db:
        conn = connect(db, key, read_only=True)
        try:
            names = [n for (n,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
                if n not in MYTAG_TABLES]
            for n in names:
                h.update(n.encode())
                cur = conn.execute(f"SELECT * FROM `{n}`")
                cols = [d[0] for d in cur.description]
                skip = [i for i, c in enumerate(cols) if c in CONTENT_COMMENT_COLS] \
                    if n == "djmdContent" and comment_tracks else []
                rows = []
                for row in cur:
                    if n == "djmdPlaylist" and str(row[0]) in playlist_ids:
                        continue
                    if skip and str(row[0]) in comment_tracks:
                        row = tuple(None if i in skip else v for i, v in enumerate(row))
                    rows.append(repr(row))
                for r in sorted(rows):
                    h.update(r.encode())
        finally:
            conn.close()
    return h.hexdigest()


def read_live_state(library_dir: Path, key: ResolvedKey) -> LibraryState:
    """Read the live library safely (via a temp copy). Works while rekordbox runs."""
    with temp_copy(library_dir) as copy:
        return read_state(copy, key)


__all__ = [
    "ALL_READ_SQL",
    "LIBRARY_FILES",
    "ROOT_PARENT",
    "connect",
    "read_live_state",
    "read_state",
    "temp_copy",
]
