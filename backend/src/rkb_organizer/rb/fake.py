"""In-memory stand-in for the rekordbox library (P3.5, NFR-4).

`FakeLibrary` holds a `LibraryState`; `FakeLibrary.session()` yields a
`FakeWriter` with the same API and the same refusals as `LibraryWriter`,
committing only if the block finishes without an error. Both are held to the
same contract by tests/test_contract.py.
"""

from __future__ import annotations

import copy
import itertools
from contextlib import contextmanager
from typing import Iterator

from .models import (PL_FOLDER, PL_SMART, ROOT_PARENT, Conditions, LibraryState, Playlist, Tag,
                     TagGroup, Track, pl_owner_key, smart_list_xml)
from .playlist_xml import XmlChange
from .writer import OwnershipError, WriteError


class FakeWriter:
    def __init__(self, state: LibraryState, owned_ids: set[str] | None, ids: Iterator[int]):
        self.state = state
        self._owned = owned_ids
        self._ids = ids
        self.created: list[str] = []
        self.changed_rows = 0
        self.xml_changes: list[XmlChange] = []

    def _bump(self, n: int = 1) -> None:
        self.changed_rows += n
        self.state.local_update_count += n

    def _check_owned(self, row_id: str) -> None:
        if self._owned is not None and row_id not in self._owned:
            raise OwnershipError(f"My Tag row {row_id} is not owned by rkb-organizer")

    def _new_id(self) -> str:
        while True:
            i = str(next(self._ids))
            if i not in self.state.groups and i not in self.state.tags and i not in self.state.playlists:
                return i

    def _created(self, i: str) -> str:
        self.created.append(i)
        if self._owned is not None:
            self._owned.add(i)
        self._bump()
        return i

    def _group(self, gid: str) -> TagGroup:
        if gid in self.state.groups:
            return self.state.groups[gid]
        if gid in self.state.tags:
            raise WriteError(f"{gid} is not a group")
        raise WriteError(f"My Tag row {gid} not found")

    def _tag(self, tid: str) -> Tag:
        if tid in self.state.tags:
            return self.state.tags[tid]
        if tid in self.state.groups:
            raise WriteError(f"{tid} is a group, not a tag")
        raise WriteError(f"My Tag row {tid} not found")

    def create_group(self, name: str, seq: int | None = None) -> str:
        i = self._new_id()
        self.state.groups[i] = TagGroup(i, name, seq)
        return self._created(i)

    def create_tag(self, name: str, group_id: str, seq: int | None = None) -> str:
        self._group(group_id)
        i = self._new_id()
        self.state.tags[i] = Tag(i, name, group_id, seq)
        return self._created(i)

    def rename(self, row_id: str, name: str) -> None:
        self._check_owned(row_id)
        if row_id in self.state.groups:
            g = self.state.groups[row_id]
            self.state.groups[row_id] = TagGroup(g.id, name, g.seq)
        else:
            t = self._tag(row_id)
            self.state.tags[row_id] = Tag(t.id, name, t.group_id, t.seq)
        self._bump()

    def set_seq(self, row_id: str, seq: int | None) -> None:
        self._check_owned(row_id)
        if row_id in self.state.groups:
            g = self.state.groups[row_id]
            self.state.groups[row_id] = TagGroup(g.id, g.name, seq)
        else:
            t = self._tag(row_id)
            self.state.tags[row_id] = Tag(t.id, t.name, t.group_id, seq)
        self._bump()

    def move_tag(self, tag_id: str, group_id: str, seq: int | None = None) -> None:
        self._check_owned(tag_id)
        t = self._tag(tag_id)
        self._group(group_id)
        self.state.tags[tag_id] = Tag(t.id, t.name, group_id, seq)
        self._bump()

    def delete_tag(self, tag_id: str) -> None:
        self._check_owned(tag_id)
        self._tag(tag_id)
        for tr, ids in list(self.state.links.items()):
            if tag_id in ids:
                self.remove_link(tr, tag_id)
        del self.state.tags[tag_id]
        self._bump()

    def delete_group(self, group_id: str) -> None:
        self._check_owned(group_id)
        self._group(group_id)
        live = sum(1 for t in self.state.tags.values() if t.group_id == group_id)
        if live:
            raise WriteError(f"group {group_id} still has {live} live tag(s)")
        del self.state.groups[group_id]
        self._bump()

    def add_link(self, content_id: str, tag_id: str) -> str | None:
        self._check_owned(tag_id)
        if tag_id in self.state.groups:
            raise WriteError("cannot link a track to a group")
        self._tag(tag_id)
        if content_id not in self.state.tracks:
            raise WriteError(f"track {content_id} not found")
        ids = self.state.links.setdefault(content_id, set())
        if tag_id in ids:
            return None
        ids.add(tag_id)
        self._bump()
        return f"link-{content_id}-{tag_id}"

    def remove_link(self, content_id: str, tag_id: str) -> int:
        self._check_owned(tag_id)
        ids = self.state.links.get(content_id, set())
        if tag_id not in ids:
            return 0
        ids.discard(tag_id)
        if not ids:
            del self.state.links[content_id]
        self._bump()
        return 1

    def set_comment(self, content_id: str, old: str, new: str) -> None:
        t = self.state.tracks.get(content_id)
        if t is None:
            raise WriteError(f"track {content_id} not found")
        if t.comment != old:
            raise WriteError(f"track {content_id}: comment changed since the preview")
        self.state.tracks[content_id] = Track(t.id, t.title, t.path, new)
        self._bump()

    # --- genre playlists (R-SYNC-12) --------------------------------------------

    def _check_owned_pl(self, playlist_id: str) -> None:
        if self._owned is not None and pl_owner_key(playlist_id) not in self._owned:
            raise OwnershipError(f"playlist {playlist_id} is not owned by rkb-organizer")

    def _playlist(self, playlist_id: str) -> Playlist:
        if playlist_id not in self.state.playlists:
            raise WriteError(f"playlist {playlist_id} not found")
        return self.state.playlists[playlist_id]

    def _check_folder(self, parent_id: str) -> None:
        if parent_id != ROOT_PARENT and self._playlist(parent_id).attribute != PL_FOLDER:
            raise WriteError(f"playlist {parent_id} is not a folder")

    def create_playlist(self, name: str, parent_id: str, seq: int,
                        conditions: Conditions | None = None) -> str:
        self._check_folder(parent_id)
        i = self._new_id()
        attr = PL_FOLDER if conditions is None else PL_SMART
        smart = None if conditions is None else smart_list_xml(i, conditions)
        self.state.playlists[i] = Playlist(i, name, attr, parent_id, seq, smart)
        self.xml_changes.append(XmlChange("add", i, parent_id, attr))
        if self._owned is not None:
            self._owned.add(pl_owner_key(i))
        self._bump()
        return i

    def update_playlist(self, playlist_id: str, *, name: str | None = None,
                        parent_id: str | None = None, seq: int | None = None,
                        conditions: Conditions | None = None) -> None:
        self._check_owned_pl(playlist_id)
        p = self._playlist(playlist_id)
        if parent_id is not None:
            self._check_folder(parent_id)
        if conditions is not None and p.attribute != PL_SMART:
            raise WriteError(f"playlist {playlist_id} is not an intelligent playlist")
        if name is None and parent_id is None and seq is None and conditions is None:
            return
        self.state.playlists[playlist_id] = Playlist(
            p.id, p.name if name is None else name, p.attribute,
            p.parent_id if parent_id is None else parent_id, p.seq if seq is None else seq,
            p.smart_list if conditions is None else smart_list_xml(p.id, conditions))
        self.xml_changes.append(XmlChange("update", p.id, parent_id or p.parent_id, p.attribute))
        self._bump()

    def delete_playlist(self, playlist_id: str) -> None:
        self._check_owned_pl(playlist_id)
        self._playlist(playlist_id)
        kids = sum(1 for p in self.state.playlists.values() if p.parent_id == playlist_id)
        if kids:
            raise WriteError(f"playlist folder {playlist_id} still holds {kids} item(s)")
        del self.state.playlists[playlist_id]
        self.xml_changes.append(XmlChange("remove", playlist_id))
        self._bump()


class FakeLibrary:
    def __init__(self, state: LibraryState | None = None, first_id: int = 1_000_000):
        self.state = state or LibraryState()
        self._ids = itertools.count(first_id)

    def read_state(self) -> LibraryState:
        return copy.deepcopy(self.state)

    @contextmanager
    def session(self, owned_ids: set[str] | None = None) -> Iterator[FakeWriter]:
        work = copy.deepcopy(self.state)
        writer = FakeWriter(work, owned_ids, self._ids)
        yield writer  # an exception here propagates and discards `work` (rollback)
        self.state = work

    # helpers for tests
    def add_track(self, tid: str, title: str | None = None, path: str | None = None,
                  comment: str = "") -> None:
        self.state.tracks[tid] = Track(tid, title, path, comment)
