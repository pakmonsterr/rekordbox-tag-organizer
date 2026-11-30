"""P2.1 write primitives, each on a fresh copy of the library snapshot."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from rkb_organizer.rb import adapter
from rkb_organizer.rb.writer import (
    ALL_WRITE_REGISTRY_SQL,
    LibraryWriter,
    OwnershipError,
    WriteError,
    rb_timestamp,
)

from .dbutil import KEY, one, other_tables_hash, rows, table_hash, usn

TS_RE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} \+00:00$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def first_track(db: Path) -> str:
    return one(db, "SELECT ID FROM djmdContent WHERE rb_local_deleted = 0 ORDER BY ID LIMIT 1")[0]


def tag_id(db: Path, name: str) -> str:
    return one(db, "SELECT ID FROM djmdMyTag WHERE Name = ? AND rb_local_deleted = 0", (name,))[0]


def test_timestamp_format():
    ts = rb_timestamp(datetime(2026, 11, 30, 1, 2, 3, 456789, tzinfo=timezone.utc))
    assert ts == "2026-11-30 01:02:03.456 +00:00"


def test_registry_sql_is_scoped():
    for sql in ALL_WRITE_REGISTRY_SQL:
        assert "registry_id = 'localUpdateCount'" in sql and "*" not in sql


def test_create_group_tag_and_link(live_copy: Path):
    before_usn = usn(live_copy)
    tags_before = table_hash(live_copy, "djmdMyTag")
    links_before = table_hash(live_copy, "djmdSongMyTag")
    others_before = other_tables_hash(live_copy)
    track = first_track(live_copy)

    with LibraryWriter.session(live_copy, KEY) as w:
        gid = w.create_group("ZZ Test", seq=99)
        tid = w.create_tag("ZZ Probe", gid, seq=1)
        lid = w.add_link(track, tid)

    g = one(live_copy, "SELECT ParentID, Attribute, Name, Seq, rb_local_deleted, UUID, rb_local_usn, created_at FROM djmdMyTag WHERE ID = ?", (gid,))
    assert g[:5] == ("root", 1, "ZZ Test", 99, 0)
    assert UUID_RE.match(g[5]) and TS_RE.match(g[7])
    t = one(live_copy, "SELECT ParentID, Attribute, Name, rb_local_usn FROM djmdMyTag WHERE ID = ?", (tid,))
    assert t[:3] == (gid, 0, "ZZ Probe")
    l = one(live_copy, "SELECT MyTagID, ContentID, TrackNo, UUID, rb_local_usn, rb_local_deleted FROM djmdSongMyTag WHERE ID = ?", (lid,))
    assert l[:3] == (tid, track, None) and l[5] == 0
    assert UUID_RE.match(lid) and UUID_RE.match(l[3]) and lid != l[3]
    assert 100 <= int(gid) < 2**32 and 100 <= int(tid) < 2**32

    # one USN per changed row, stamped in order, registry updated once
    assert usn(live_copy) == before_usn + 3
    assert (g[6], t[3], l[4]) == (before_usn + 1, before_usn + 2, before_usn + 3)

    # nothing else changed
    assert table_hash(live_copy, "djmdMyTag", {gid, tid}) == tags_before
    assert table_hash(live_copy, "djmdSongMyTag", {lid}) == links_before
    assert other_tables_hash(live_copy) == others_before

    state = adapter.read_state(live_copy, KEY)
    assert state.group_by_name("ZZ Test") and tid in state.links[track]


def test_rename_move_seq_and_soft_delete(live_copy: Path):
    track = first_track(live_copy)
    with LibraryWriter.session(live_copy, KEY) as w:
        g1 = w.create_group("ZZ A")
        g2 = w.create_group("ZZ B")
        t = w.create_tag("ZZ x", g1)
        w.add_link(track, t)
    others = other_tables_hash(live_copy)
    u0 = usn(live_copy)

    with LibraryWriter.session(live_copy, KEY) as w:
        w.rename(t, "ZZ y")
        w.move_tag(t, g2, seq=7)
        w.set_seq(g2, 50)
    assert one(live_copy, "SELECT Name, ParentID, Seq FROM djmdMyTag WHERE ID = ?", (t,)) == ("ZZ y", g2, 7)
    assert usn(live_copy) == u0 + 3
    # link survives rename + move (same tag ID)
    assert t in adapter.read_state(live_copy, KEY).links[track]

    with LibraryWriter.session(live_copy, KEY) as w:
        w.delete_tag(t)  # soft-deletes the tag and its link
        w.delete_group(g1)
    assert one(live_copy, "SELECT rb_local_deleted FROM djmdMyTag WHERE ID = ?", (t,)) == (1,)
    assert rows(live_copy, "SELECT rb_local_deleted FROM djmdSongMyTag WHERE MyTagID = ?", (t,)) == [(1,)]
    assert usn(live_copy) == u0 + 3 + 3  # link + tag + group
    state = adapter.read_state(live_copy, KEY)
    assert t not in state.tags and g1 not in state.groups and g2 in state.groups
    assert other_tables_hash(live_copy) == others


def test_add_link_is_idempotent_and_remove_link(live_copy: Path):
    track = first_track(live_copy)
    with LibraryWriter.session(live_copy, KEY) as w:
        g = w.create_group("ZZ G")
        t = w.create_tag("ZZ t", g)
        assert w.add_link(track, t) is not None
        assert w.add_link(track, t) is None
    with LibraryWriter.session(live_copy, KEY) as w:
        assert w.remove_link(track, t) == 1
        assert w.remove_link(track, t) == 0
        assert w.add_link(track, t) is not None  # re-add after removal = new row
    live = rows(live_copy, "SELECT count(*) FROM djmdSongMyTag WHERE MyTagID = ? AND rb_local_deleted = 0", (t,))
    assert live == [(1,)]


def test_failure_rolls_back_everything(live_copy: Path):
    tags = table_hash(live_copy, "djmdMyTag")
    links = table_hash(live_copy, "djmdSongMyTag")
    u0 = usn(live_copy)
    with pytest.raises(WriteError):
        with LibraryWriter.session(live_copy, KEY) as w:
            g = w.create_group("ZZ rollback")
            w.create_tag("ZZ t", g)
            w.add_link("no-such-track", tag_id(live_copy, "tech house"))
    assert table_hash(live_copy, "djmdMyTag") == tags
    assert table_hash(live_copy, "djmdSongMyTag") == links
    assert usn(live_copy) == u0


def test_ownership_guard_blocks_foreign_rows(live_copy: Path):
    tags = table_hash(live_copy, "djmdMyTag")
    links = table_hash(live_copy, "djmdSongMyTag")
    vibe_tag = tag_id(live_copy, "long vocal")  # Elements group: foreign
    genre_group = one(live_copy, "SELECT ID FROM djmdMyTag WHERE Name = 'Genre' AND ParentID = 'root'")[0]
    for op in (
        lambda w: w.rename(vibe_tag, "hacked"),
        lambda w: w.delete_tag(vibe_tag),
        lambda w: w.add_link(first_track(live_copy), vibe_tag),
        lambda w: w.delete_group(genre_group),
    ):
        with pytest.raises(OwnershipError):
            with LibraryWriter.session(live_copy, KEY, owned_ids=set()) as w:
                op(w)
    assert table_hash(live_copy, "djmdMyTag") == tags
    assert table_hash(live_copy, "djmdSongMyTag") == links


def test_owned_set_grows_with_created_rows(live_copy: Path):
    owned: set[str] = set()
    with LibraryWriter.session(live_copy, KEY, owned_ids=owned) as w:
        g = w.create_group("ZZ owned")
        t = w.create_tag("ZZ t", g)
        w.rename(t, "ZZ t2")  # allowed: created in this session
    assert {g, t} <= owned


def test_structural_misuse_rejected(live_copy: Path):
    genre = one(live_copy, "SELECT ID FROM djmdMyTag WHERE Name = 'Genre' AND ParentID = 'root'")[0]
    th = tag_id(live_copy, "tech house")
    with LibraryWriter.session(live_copy, KEY) as w:
        with pytest.raises(WriteError):
            w.create_tag("x", th)  # parent is a tag, not a group
        with pytest.raises(WriteError):
            w.add_link(first_track(live_copy), genre)  # link to a group
        with pytest.raises(WriteError):
            w.delete_group(genre)  # has live tags
        with pytest.raises(WriteError):
            w.rename("does-not-exist", "x")
