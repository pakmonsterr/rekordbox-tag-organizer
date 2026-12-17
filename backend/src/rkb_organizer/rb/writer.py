"""Write primitives for My Tags (P2.1, design §3.4).

Conventions copied from rows rekordbox itself wrote (research §3):
- tag / group ID: random uint32 >= 100 not already used, as a string
- link ID: a UUID4 string; every row also gets its own, separate UUID4
- timestamps: UTC text 'YYYY-MM-DD HH:MM:SS.mmm +00:00'
- TrackNo NULL; rb_data_status / rb_local_data_status / rb_local_synced 0
- delete = soft delete (rb_local_deleted = 1)
- every changed row: localUpdateCount += 1 and rb_local_usn = new value,
  updated_at = now; the registry row is written once, at commit

All operations of one `LibraryWriter.session(...)` run in a single
`BEGIN IMMEDIATE` transaction: any exception rolls everything back.

Track comments (R-SYNC-11) are the one write outside My Tag: `set_comment`
changes djmdContent.Commnt with the same USN pattern, and nothing else.

Genre playlists (R-SYNC-12) are the second: folders and intelligent
playlists in djmdPlaylist, created, changed and deleted only if the app owns
them (`pl:<ID>` in `owned_ids`). Each change is also queued in
`xml_changes` for masterPlaylists6.xml, which the caller writes after the
transaction commits.

Safety: an optional `owned_ids` set restricts which existing tag/group rows
may be modified (AGENTS.md rule 5). Rows created in the session are added
to it automatically. Callers outside tests should always pass it.
"""

from __future__ import annotations

import secrets
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

import sqlcipher3

from .adapter import connect
from .key import ResolvedKey
from .models import (PL_FOLDER, PL_SMART, ROOT_PARENT, Conditions, pl_owner_key,
                     smart_list_xml)
from .playlist_xml import XmlChange

SQL_GET_USN = "SELECT int_1 FROM agentRegistry WHERE registry_id = 'localUpdateCount'"
SQL_SET_USN = (
    "UPDATE agentRegistry SET int_1 = ?, updated_at = ? WHERE registry_id = 'localUpdateCount'"
)

ALL_WRITE_REGISTRY_SQL = (SQL_GET_USN, SQL_SET_USN)


class OwnershipError(PermissionError):
    """Attempt to modify a My Tag row the app does not own."""


class WriteError(RuntimeError):
    pass


def rb_timestamp(dt: datetime | None = None) -> str:
    dt = (dt or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M:%S.") + f"{dt.microsecond // 1000:03d} +00:00"


class LibraryWriter:
    def __init__(
        self,
        conn: sqlcipher3.Connection,
        owned_ids: set[str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self._conn = conn
        self._owned = owned_ids
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        row = conn.execute(SQL_GET_USN).fetchone()
        if row is None or row[0] is None:
            raise WriteError("agentRegistry.localUpdateCount missing")
        self._usn_start = int(row[0])
        self._usn = self._usn_start
        self.created: list[str] = []
        self.changed_rows = 0
        self.xml_changes: list[XmlChange] = []

    # --- session -----------------------------------------------------------

    @classmethod
    @contextmanager
    def session(
        cls,
        db_path: Path,
        key: ResolvedKey,
        owned_ids: set[str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> Iterator["LibraryWriter"]:
        conn = connect(db_path, key, read_only=False)
        conn.isolation_level = None  # explicit transaction control
        try:
            conn.execute("BEGIN IMMEDIATE")
            writer = cls(conn, owned_ids, clock)
            try:
                yield writer
                writer._flush_usn()
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    @property
    def usn(self) -> int:
        return self._usn

    # --- internals ---------------------------------------------------------

    def _now(self) -> str:
        return rb_timestamp(self._clock())

    def _bump(self) -> int:
        self._usn += 1
        self.changed_rows += 1
        return self._usn

    def _flush_usn(self) -> None:
        if self._usn != self._usn_start:
            self._conn.execute(SQL_SET_USN, (self._usn, self._now()))

    def _check_owned(self, row_id: str) -> None:
        if self._owned is not None and row_id not in self._owned:
            raise OwnershipError(f"My Tag row {row_id} is not owned by rkb-organizer")

    def _mytag_row(self, row_id: str) -> tuple:
        row = self._conn.execute(
            "SELECT ID, ParentID, Attribute, rb_local_deleted FROM djmdMyTag WHERE ID = ?",
            (row_id,),
        ).fetchone()
        if row is None:
            raise WriteError(f"My Tag row {row_id} not found")
        if row[3]:
            raise WriteError(f"My Tag row {row_id} is deleted")
        return row

    def _new_mytag_id(self) -> str:
        for _ in range(10_000):
            candidate = str(int.from_bytes(secrets.token_bytes(4), "big"))
            if int(candidate) < 100:
                continue
            hit = self._conn.execute(
                "SELECT 1 FROM djmdMyTag WHERE ID = ?", (candidate,)
            ).fetchone()
            if hit is None:
                return candidate
        raise WriteError("could not generate an unused My Tag ID")

    def _insert_mytag(self, name: str, parent_id: str, attribute: int, seq: int | None) -> str:
        new_id = self._new_mytag_id()
        now = self._now()
        self._conn.execute(
            "INSERT INTO djmdMyTag (ID, Seq, Name, Attribute, ParentID, UUID, "
            "rb_data_status, rb_local_data_status, rb_local_deleted, rb_local_synced, "
            "usn, rb_local_usn, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 0, 0, 0, 0, NULL, ?, ?, ?)",
            (new_id, seq, name, attribute, parent_id, str(uuid.uuid4()), self._bump(), now, now),
        )
        self.created.append(new_id)
        if self._owned is not None:
            self._owned.add(new_id)
        return new_id

    def _update_mytag(self, row_id: str, **cols) -> None:
        sets = ", ".join(f"{c} = ?" for c in cols)
        self._conn.execute(
            f"UPDATE djmdMyTag SET {sets}, rb_local_usn = ?, updated_at = ? WHERE ID = ?",
            (*cols.values(), self._bump(), self._now(), row_id),
        )

    # --- groups & tags -----------------------------------------------------

    def create_group(self, name: str, seq: int | None = None) -> str:
        return self._insert_mytag(name, ROOT_PARENT, 1, seq)

    def create_tag(self, name: str, group_id: str, seq: int | None = None) -> str:
        grp = self._mytag_row(group_id)
        if grp[1] != ROOT_PARENT:
            raise WriteError(f"{group_id} is not a group")
        return self._insert_mytag(name, group_id, 0, seq)

    def rename(self, row_id: str, name: str) -> None:
        self._check_owned(row_id)
        self._mytag_row(row_id)
        self._update_mytag(row_id, Name=name)

    def set_seq(self, row_id: str, seq: int | None) -> None:
        self._check_owned(row_id)
        self._mytag_row(row_id)
        self._update_mytag(row_id, Seq=seq)

    def move_tag(self, tag_id: str, group_id: str, seq: int | None = None) -> None:
        self._check_owned(tag_id)
        tag = self._mytag_row(tag_id)
        if tag[1] == ROOT_PARENT:
            raise WriteError(f"{tag_id} is a group, not a tag")
        grp = self._mytag_row(group_id)
        if grp[1] != ROOT_PARENT:
            raise WriteError(f"{group_id} is not a group")
        self._update_mytag(tag_id, ParentID=group_id, Seq=seq)

    def delete_tag(self, tag_id: str) -> None:
        """Soft-delete a tag and all of its live links."""
        self._check_owned(tag_id)
        tag = self._mytag_row(tag_id)
        if tag[1] == ROOT_PARENT:
            raise WriteError(f"{tag_id} is a group; use delete_group")
        for (link_id,) in self._conn.execute(
            "SELECT ID FROM djmdSongMyTag WHERE MyTagID = ? AND COALESCE(rb_local_deleted,0) = 0",
            (tag_id,),
        ).fetchall():
            self._soft_delete_link_row(link_id)
        self._update_mytag(tag_id, rb_local_deleted=1)

    def delete_group(self, group_id: str) -> None:
        """Soft-delete an empty group. Refuses if it still has live tags."""
        self._check_owned(group_id)
        grp = self._mytag_row(group_id)
        if grp[1] != ROOT_PARENT:
            raise WriteError(f"{group_id} is not a group")
        live = self._conn.execute(
            "SELECT count(*) FROM djmdMyTag WHERE ParentID = ? AND COALESCE(rb_local_deleted,0) = 0",
            (group_id,),
        ).fetchone()[0]
        if live:
            raise WriteError(f"group {group_id} still has {live} live tag(s)")
        self._update_mytag(group_id, rb_local_deleted=1)

    # --- links -------------------------------------------------------------

    def add_link(self, content_id: str, tag_id: str) -> str | None:
        """Link a track to a tag. Returns the new link ID, or None if already linked."""
        self._check_owned(tag_id)
        tag = self._mytag_row(tag_id)
        if tag[1] == ROOT_PARENT:
            raise WriteError("cannot link a track to a group")
        track = self._conn.execute(
            "SELECT 1 FROM djmdContent WHERE ID = ? AND COALESCE(rb_local_deleted,0) = 0",
            (content_id,),
        ).fetchone()
        if track is None:
            raise WriteError(f"track {content_id} not found")
        existing = self._conn.execute(
            "SELECT 1 FROM djmdSongMyTag WHERE ContentID = ? AND MyTagID = ? "
            "AND COALESCE(rb_local_deleted,0) = 0",
            (content_id, tag_id),
        ).fetchone()
        if existing:
            return None
        link_id = str(uuid.uuid4())
        now = self._now()
        self._conn.execute(
            "INSERT INTO djmdSongMyTag (ID, MyTagID, ContentID, TrackNo, UUID, "
            "rb_data_status, rb_local_data_status, rb_local_deleted, rb_local_synced, "
            "usn, rb_local_usn, created_at, updated_at) "
            "VALUES (?, ?, ?, NULL, ?, 0, 0, 0, 0, NULL, ?, ?, ?)",
            (link_id, tag_id, content_id, str(uuid.uuid4()), self._bump(), now, now),
        )
        return link_id

    def remove_link(self, content_id: str, tag_id: str) -> int:
        """Soft-delete live links between a track and a tag. Returns how many."""
        self._check_owned(tag_id)
        rows = self._conn.execute(
            "SELECT ID FROM djmdSongMyTag WHERE ContentID = ? AND MyTagID = ? "
            "AND COALESCE(rb_local_deleted,0) = 0",
            (content_id, tag_id),
        ).fetchall()
        for (link_id,) in rows:
            self._soft_delete_link_row(link_id)
        return len(rows)

    # --- track comments (R-SYNC-11) ------------------------------------------

    def set_comment(self, content_id: str, old: str, new: str) -> None:
        """Set a track's Comments. Refuses unless it still reads `old` (what the
        plan was made from), so nothing the owner typed is overwritten."""
        row = self._conn.execute(
            "SELECT Commnt FROM djmdContent WHERE ID = ? AND COALESCE(rb_local_deleted,0) = 0",
            (content_id,),
        ).fetchone()
        if row is None:
            raise WriteError(f"track {content_id} not found")
        if (row[0] or "") != old:
            raise WriteError(f"track {content_id}: comment changed since the preview")
        self._conn.execute(
            "UPDATE djmdContent SET Commnt = ?, rb_local_usn = ?, updated_at = ? WHERE ID = ?",
            (new, self._bump(), self._now(), content_id),
        )

    # --- genre playlists (R-SYNC-12) --------------------------------------------

    def _check_owned_pl(self, playlist_id: str) -> None:
        if self._owned is not None and pl_owner_key(playlist_id) not in self._owned:
            raise OwnershipError(f"playlist {playlist_id} is not owned by rkb-organizer")

    def _playlist_row(self, playlist_id: str) -> tuple:
        row = self._conn.execute(
            "SELECT ID, Attribute, ParentID FROM djmdPlaylist "
            "WHERE ID = ? AND COALESCE(rb_local_deleted,0) = 0", (playlist_id,)).fetchone()
        if row is None:
            raise WriteError(f"playlist {playlist_id} not found")
        return row

    def _check_folder(self, parent_id: str) -> None:
        if parent_id == ROOT_PARENT:
            return
        if self._playlist_row(parent_id)[1] != PL_FOLDER:
            raise WriteError(f"playlist {parent_id} is not a folder")

    def _new_playlist_id(self) -> str:
        for _ in range(10_000):
            candidate = str(int.from_bytes(secrets.token_bytes(4), "big"))
            if int(candidate) < 100:
                continue
            if self._conn.execute("SELECT 1 FROM djmdPlaylist WHERE ID = ?",
                                  (candidate,)).fetchone() is None:
                return candidate
        raise WriteError("could not generate an unused playlist ID")

    def _stamp_ms(self) -> int:
        return int(self._clock().timestamp() * 1000)

    def create_playlist(self, name: str, parent_id: str, seq: int,
                        conditions: Conditions | None = None) -> str:
        """A folder (conditions None) or an intelligent playlist on Comments."""
        self._check_folder(parent_id)
        new_id = self._new_playlist_id()
        attr = PL_FOLDER if conditions is None else PL_SMART
        smart = None if conditions is None else smart_list_xml(new_id, conditions)
        now = self._now()
        self._conn.execute(
            "INSERT INTO djmdPlaylist (ID, Seq, Name, ImagePath, Attribute, ParentID, SmartList, "
            "UUID, rb_data_status, rb_local_data_status, rb_local_deleted, rb_local_synced, "
            "usn, rb_local_usn, created_at, updated_at) "
            "VALUES (?, ?, ?, NULL, ?, ?, ?, ?, 0, 0, 0, 0, NULL, ?, ?, ?)",
            (new_id, seq, name, attr, parent_id, smart, str(uuid.uuid4()), self._bump(), now, now))
        self.xml_changes.append(XmlChange("add", new_id, parent_id, attr, self._stamp_ms()))
        if self._owned is not None:
            self._owned.add(pl_owner_key(new_id))
        return new_id

    def update_playlist(self, playlist_id: str, *, name: str | None = None,
                        parent_id: str | None = None, seq: int | None = None,
                        conditions: Conditions | None = None) -> None:
        self._check_owned_pl(playlist_id)
        _, attr, cur_parent = self._playlist_row(playlist_id)
        cols: dict = {}
        if name is not None:
            cols["Name"] = name
        if parent_id is not None:
            self._check_folder(parent_id)
            cols["ParentID"] = parent_id
        if seq is not None:
            cols["Seq"] = seq
        if conditions is not None:
            if attr != PL_SMART:
                raise WriteError(f"playlist {playlist_id} is not an intelligent playlist")
            cols["SmartList"] = smart_list_xml(playlist_id, conditions)
        if not cols:
            return
        sets = ", ".join(f"{c} = ?" for c in cols)
        self._conn.execute(
            f"UPDATE djmdPlaylist SET {sets}, rb_local_usn = ?, updated_at = ? WHERE ID = ?",
            (*cols.values(), self._bump(), self._now(), playlist_id))
        self.xml_changes.append(XmlChange("update", playlist_id, parent_id or str(cur_parent),
                                          int(attr), self._stamp_ms()))

    def delete_playlist(self, playlist_id: str) -> None:
        """Remove one of the app's playlists or (empty) folders. Rows are removed
        outright, as pyrekordbox and rekordbox do for playlists (research §11)."""
        self._check_owned_pl(playlist_id)
        self._playlist_row(playlist_id)
        kids = self._conn.execute(
            "SELECT count(*) FROM djmdPlaylist WHERE ParentID = ? AND COALESCE(rb_local_deleted,0) = 0",
            (playlist_id,)).fetchone()[0]
        if kids:
            raise WriteError(f"playlist folder {playlist_id} still holds {kids} item(s)")
        songs = self._conn.execute(
            "SELECT count(*) FROM djmdSongPlaylist WHERE PlaylistID = ?", (playlist_id,)).fetchone()[0]
        if songs:
            raise WriteError(f"playlist {playlist_id} holds {songs} track row(s); not one of ours")
        self._conn.execute("DELETE FROM djmdPlaylist WHERE ID = ?", (playlist_id,))
        self._bump()
        self.xml_changes.append(XmlChange("remove", playlist_id))

    def _soft_delete_link_row(self, link_id: str) -> None:
        self._conn.execute(
            "UPDATE djmdSongMyTag SET rb_local_deleted = 1, rb_local_usn = ?, updated_at = ? "
            "WHERE ID = ?",
            (self._bump(), self._now(), link_id),
        )
