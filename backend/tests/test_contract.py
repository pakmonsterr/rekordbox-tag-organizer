"""P3.5: the same contract suite runs against FakeLibrary and the real adapter.

Each backend exposes: `read()` -> LibraryState and `session(owned)` -> writer.
The real one works on a per-test copy of the library fixture.
"""

from __future__ import annotations

import copy
from contextlib import contextmanager
from pathlib import Path

import pytest

from rkb_organizer.domain.apply import apply_plan, next_snapshot
from rkb_organizer.domain.graph import Graph
from rkb_organizer.domain.planner import compute_plan
from rkb_organizer.domain.snapshot import TaxonomySnapshot
from rkb_organizer.rb import adapter
from rkb_organizer.rb.fake import FakeLibrary
from rkb_organizer.rb.writer import LibraryWriter, OwnershipError, WriteError

from .dbutil import KEY


class RealBackend:
    def __init__(self, db: Path):
        self.db = db

    def read(self):
        return adapter.read_state(self.db, KEY)

    def session(self, owned=None):
        return LibraryWriter.session(self.db, KEY, owned)


class FakeBackend:
    def __init__(self, db: Path):
        # seeded from the same fixture so both start identical
        self.lib = FakeLibrary(adapter.read_state(db, KEY))

    def read(self):
        return self.lib.read_state()

    def session(self, owned=None):
        return self.lib.session(owned)


@pytest.fixture(params=["fake", "real"])
def backend(request, live_copy: Path):
    return FakeBackend(live_copy) if request.param == "fake" else RealBackend(live_copy)


def a_track(state) -> str:
    return sorted(state.tracks)[0]


def test_create_link_rename_move_delete(backend):
    s0 = backend.read()
    tr = a_track(s0)
    with backend.session() as w:
        g1 = w.create_group("ZZ A", 50)
        g2 = w.create_group("ZZ B", 51)
        t = w.create_tag("x", g1, 1)
        assert w.add_link(tr, t) is not None
        assert w.add_link(tr, t) is None  # idempotent
        w.rename(t, "y")
        w.move_tag(t, g2, 3)
    s1 = backend.read()
    assert s1.groups[g1].name == "ZZ A" and s1.groups[g2].seq == 51
    assert s1.tags[t].name == "y" and s1.tags[t].group_id == g2 and s1.tags[t].seq == 3
    assert t in s1.links[tr]
    assert s1.local_update_count > s0.local_update_count
    with backend.session() as w:
        assert w.remove_link(tr, t) == 1
        assert w.remove_link(tr, t) == 0
        w.delete_tag(t)
        w.delete_group(g1)
    s2 = backend.read()
    assert t not in s2.tags and g1 not in s2.groups and g2 in s2.groups
    assert s2.links == s0.links


def test_delete_tag_drops_its_links(backend):
    tr = a_track(backend.read())
    with backend.session() as w:
        g = w.create_group("ZZ", 50)
        t = w.create_tag("x", g)
        w.add_link(tr, t)
        w.delete_tag(t)
    s = backend.read()
    assert t not in s.links.get(tr, set())


def test_refusals(backend):
    s0 = backend.read()
    tr = a_track(s0)
    foreign_tag = next(iter(s0.tags))
    foreign_group = next(iter(s0.groups))
    with pytest.raises(OwnershipError):
        with backend.session(owned=set()) as w:
            w.rename(foreign_tag, "hacked")
    with pytest.raises(OwnershipError):
        with backend.session(owned=set()) as w:
            w.add_link(tr, foreign_tag)
    with pytest.raises(WriteError):
        with backend.session() as w:
            w.delete_group(foreign_group if s0.tags_in_group(foreign_group) else "nope")
    with pytest.raises(WriteError):
        with backend.session() as w:
            w.add_link("no-such-track", foreign_tag)
    with pytest.raises(WriteError):
        with backend.session() as w:
            w.create_tag("x", foreign_tag)  # a tag is not a group
    with pytest.raises(WriteError):
        with backend.session() as w:
            w.add_link(tr, foreign_group)
    assert backend.read() == s0


def test_error_mid_session_rolls_back(backend):
    s0 = backend.read()
    with pytest.raises(RuntimeError):
        with backend.session() as w:
            g = w.create_group("ZZ", 50)
            w.create_tag("x", g)
            raise RuntimeError("boom")
    assert backend.read() == s0


def test_owned_set_grows_with_created_rows(backend):
    owned: set[str] = set()
    with backend.session(owned) as w:
        g = w.create_group("ZZ", 50)
        t = w.create_tag("x", g)
        w.rename(t, "y")  # allowed: created in this session
    assert {g, t} <= owned


def test_full_sync_is_identical_on_both(live_copy: Path, tmp_path: Path):
    """Plan + apply against both backends → same resulting state (up to new IDs)."""
    state = adapter.read_state(live_copy, KEY)
    genre = state.group_by_name("Genre")
    g = Graph()
    g.add_node("EDM", 0, key="edm")
    picked = [t for t in state.tags_in_group(genre.id) if t.name in ("tech house", "electro house")]
    for t in picked:
        g.add_node(t.name, 1, ["edm"], rb_tag_id=t.id)
    results = []
    for be in (FakeBackend(live_copy), RealBackend(live_copy)):
        plan = compute_plan(g, be.read(), TaxonomySnapshot(), source_group_id=genre.id)
        with be.session(set(plan.owned_ids)) as w:
            g2 = apply_plan(plan, w, g)
        snap = next_snapshot(plan, g2)
        after = be.read()
        again = compute_plan(g2, after, snap, source_group_id=genre.id)
        assert again.is_noop
        edm = g2.nodes["edm"].rb_tag_id
        results.append((
            plan.summary(),
            {tr for tr, ids in after.links.items() if edm in ids},
            {k: (v.name, v.seq) for k, v in after.tags.items() if k not in plan.owned_ids and k != edm},
        ))
    assert results[0] == results[1]
    summary, edm_tracks, _ = results[0]
    assert summary["groups_created"] == 2 and summary["tags_moved"] == 2 and summary["tags_created"] == 1
    assert len(edm_tracks) == len({tr for tr, ids in state.links.items() if ids & {t.id for t in picked}})
