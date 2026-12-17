"""P3.3 sync planner: requirement scenarios + properties (run against FakeLibrary)."""

from __future__ import annotations

import copy

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rkb_organizer.domain.apply import PlanBlocked, apply_plan, next_snapshot
from rkb_organizer.domain.graph import Graph
from rkb_organizer.domain.planner import (
    AddLink,
    DeletedLeafConflict,
    DeleteGroup,
    NameConflict,
    Plan,
    RemoveLink,
    compute_plan,
)
from rkb_organizer.domain.snapshot import TaxonomySnapshot
from rkb_organizer.rb.fake import FakeLibrary
from rkb_organizer.rb.models import Tag, TagGroup

from .test_graph import dags, sample


class World:
    """A fake library + graph + snapshot, synced the way P4 will do it."""

    def __init__(self, graph: Graph | None = None, tracks: int = 5):
        self.lib = FakeLibrary()
        for i in range(1, tracks + 1):
            self.lib.add_track(f"t{i}", f"Track {i}", f"/music/{i}.mp3")
        # a foreign group the owner uses for vibes
        self.lib.state.groups["900"] = TagGroup("900", "Vibe", 1)
        self.lib.state.tags["901"] = Tag("901", "Dark", "900", 1)
        self.lib.state.links["t1"] = {"901"}
        self.graph = graph or sample()
        self.snap = TaxonomySnapshot()

    def plan(self, **kw) -> Plan:
        return compute_plan(self.graph, self.lib.read_state(), self.snap, **kw)

    def sync(self, **kw) -> Plan:
        plan = self.plan(**kw)
        ids: dict[str, str] = {}
        with self.lib.session(set(plan.owned_ids)) as w:
            new_graph = apply_plan(plan, w, self.graph, ids)
        self.graph = new_graph
        self.snap = next_snapshot(plan, new_graph, playlist_ids=ids)
        return plan

    def tid(self, node: str) -> str:
        return self.graph.nodes[node].rb_tag_id

    def tag(self, track: str, *nodes: str) -> None:  # the owner tags in rekordbox
        for n in nodes:
            self.lib.state.links.setdefault(track, set()).add(self.tid(n))

    def untag(self, track: str, *nodes: str) -> None:
        for n in nodes:
            self.lib.state.links[track].discard(self.tid(n))

    def genres(self, track: str) -> set[str]:
        by = self.graph.by_rb_tag_id()
        return {by[t] for t in self.lib.state.links.get(track, ()) if t in by}


@pytest.fixture
def w() -> World:
    w = World()
    w.sync()
    return w


def test_first_sync_creates_groups_and_tags_in_order():
    w = World()
    p = w.sync()
    assert [(g.name, g.seq) for g in p.create_groups] == [("Genre L0", 2), ("Genre L1", 3), ("Genre L2", 4)]
    assert [(t.name, t.seq) for t in p.create_tags] == [
        ("Electronic", 1), ("House", 1), ("Techno", 2), ("Deep House", 1), ("Tech House", 2)]
    assert not p.link_adds and not p.link_removes
    assert w.plan().is_noop


def test_leaf_gets_all_ancestors(w: World):
    w.tag("t2", "tech-house")
    p = w.sync()
    assert {a.node for a in p.link_adds} == {"house", "techno", "electronic"}
    assert w.genres("t2") == {"tech-house", "house", "techno", "electronic"}
    assert w.snap.tracks["t2"].leaves == {"tech-house"}
    assert w.plan().is_noop


def test_ac_removing_tech_house_removes_its_ancestors(w: World):
    """R-SYNC-4 AC 1."""
    w.tag("t2", "tech-house")
    w.sync()
    w.untag("t2", "tech-house")
    w.sync()
    assert w.genres("t2") == set()
    assert "t2" not in w.snap.tracks


def test_ac_deep_house_keeps_shared_ancestors(w: World):
    """R-SYNC-4 AC 2."""
    w.tag("t2", "tech-house", "deep-house")
    w.sync()
    w.untag("t2", "tech-house")
    p = w.sync()
    assert w.genres("t2") == {"deep-house", "house", "electronic"}
    assert {r.node for r in p.link_removes} == {"techno"}


def test_removed_ancestor_is_flagged_and_readded(w: World):
    """R-SYNC-5."""
    w.tag("t2", "tech-house")
    w.sync()
    w.untag("t2", "house")
    p = w.plan()
    assert [(r.track, r.node, r.implied_by) for r in p.implied_readds] == [("t2", "house", ("tech-house",))]
    assert p.link_adds == [AddLink("t2", "house")]


def test_no_snapshot_leaves_are_minimal_tags(w: World):
    """R-SYNC-6."""
    w.snap.tracks.clear()
    w.tag("t3", "house", "tech-house")
    p = w.plan()
    assert p.tracks["t3"].leaves == {"tech-house"}
    assert {a.node for a in p.link_adds} == {"techno", "electronic"}


def test_owner_adds_tag_to_tracked_track(w: World):
    w.tag("t2", "deep-house")
    w.sync()
    w.tag("t2", "techno")
    w.sync()
    assert w.snap.tracks["t2"].leaves == {"deep-house", "techno"}
    w.tag("t2", "tech-house")  # now implies both house and techno
    w.sync()
    assert w.snap.tracks["t2"].leaves == {"deep-house", "tech-house"}


def test_unknown_genre_is_reported_and_left_alone(w: World):
    """R-SYNC-9."""
    l1 = w.graph.managed_groups[1]
    w.lib.state.tags["777"] = Tag("777", "Garage", l1, 9)
    w.lib.state.links.setdefault("t4", set()).add("777")
    p = w.plan()
    assert [(u.name, u.level, u.tracks) for u in p.unknown_tags] == [("Garage", 1, 1)]
    assert "777" not in p.owned_ids
    assert all(getattr(op, "tag_id", None) != "777" for op in p.db_ops())
    w.sync()
    assert "777" in w.lib.state.tags and "777" in w.lib.state.links["t4"]


def test_foreign_rows_untouched(w: World):
    """R-RB-4."""
    w.tag("t1", "tech-house")
    foreign_before = {k: v for k, v in w.lib.state.tags.items() if v.group_id == "900"}
    p = w.sync()
    assert not ({"900", "901"} & p.owned_ids)
    assert {k: v for k, v in w.lib.state.tags.items() if v.group_id == "900"} == foreign_before
    assert "901" in w.lib.state.links["t1"]
    assert w.lib.state.groups["900"] == TagGroup("900", "Vibe", 1)


def test_app_rename_is_applied(w: World):
    w.graph.rename("techno", "Techno (all)")
    p = w.sync()
    assert [(r.old, r.new) for r in p.renames] == [("Techno", "Techno (all)")]
    assert w.lib.state.tags[w.tid("techno")].name == "Techno (all)"


def test_rekordbox_rename_is_a_conflict_until_resolved(w: World):
    """OQ-07."""
    tid = w.tid("techno")
    t = w.lib.state.tags[tid]
    w.lib.state.tags[tid] = Tag(t.id, "Techno!", t.group_id, t.seq)
    p = w.plan()
    assert p.blocked and p.conflicts == [NameConflict("techno", "Techno", "Techno!")]
    with pytest.raises(PlanBlocked):
        w.sync()
    assert w.plan(name_choices={"techno": "app"}).renames[0].new == "Techno"
    w.sync(name_choices={"techno": "rekordbox"})
    assert w.graph.nodes["techno"].name == "Techno!"
    assert w.plan().is_noop


def test_deleting_a_used_genre_requires_a_choice(w: World):
    """OQ-05 / R-GRAPH-6."""
    w.tag("t2", "deep-house")
    w.tag("t3", "deep-house", "techno")
    w.sync()
    dh = w.tid("deep-house")
    w.graph.delete_node("deep-house")
    p = w.plan()
    assert p.conflicts == [DeletedLeafConflict("deep-house", "Deep House", 2)]

    reassign = w.plan(delete_choices={"deep-house": "reassign"})
    assert not reassign.blocked
    assert [d.tag_id for d in reassign.delete_tags] == [dh]
    assert reassign.tracks["t2"].leaves == {"house"}

    w.sync(delete_choices={"deep-house": "remove"})
    assert dh not in w.lib.state.tags
    assert w.genres("t2") == set()
    assert w.genres("t3") == {"techno", "electronic"}
    assert w.plan().is_noop


def test_relevel_moves_tag_and_keeps_links(w: World):
    w.tag("t2", "deep-house")
    w.sync()
    tid = w.tid("deep-house")
    w.graph.remove_edge("house", "deep-house")
    w.graph.add_edge("electronic", "deep-house")
    w.graph.set_level("deep-house", 1)
    p = w.sync()
    assert [(m.tag_id, m.level) for m in p.moves] == [(tid, 1)]
    assert w.lib.state.tags[tid].group_id == w.graph.managed_groups[1]
    assert w.genres("t2") == {"deep-house", "electronic"}


def test_import_moves_tags_out_of_source_group_and_offers_delete():
    """R-IMP-2 / R-IMP-5."""
    w = World(graph=Graph())
    st_ = w.lib.state
    st_.groups["1"] = TagGroup("1", "Genre", 0)
    st_.tags["11"] = Tag("11", "tech house", "1", 1)
    st_.tags["12"] = Tag("12", "nEDM - kpop", "1", 2)
    st_.links["t2"] = {"11"}
    w.graph.add_node("EDM", 0, key="edm")
    w.graph.add_node("non-EDM", 0, key="non-edm")
    w.graph.add_node("tech house", 1, ["edm"], key="tech-house", rb_tag_id="11")
    w.graph.add_node("kpop", 1, ["non-edm"], key="kpop", rb_tag_id="12")
    p = w.plan(source_group_id="1")
    assert {m.tag_id for m in p.moves} == {"11", "12"}
    assert [(r.old, r.new) for r in p.renames] == [("nEDM - kpop", "kpop")]
    assert p.offer_delete_group == DeleteGroup("1", "Genre") and not p.delete_groups
    assert "1" not in p.owned_ids
    w.sync(source_group_id="1", delete_source_group=True)
    assert "1" not in w.lib.state.groups
    assert w.genres("t2") == {"tech-house", "edm"}


def test_source_group_not_offered_while_it_has_other_tags():
    w = World(graph=Graph())
    w.lib.state.groups["1"] = TagGroup("1", "Genre", 0)
    w.lib.state.tags["11"] = Tag("11", "tech house", "1", 1)
    w.lib.state.tags["13"] = Tag("13", "[fx]", "1", 3)
    w.graph.add_node("tech house", 0, key="tech-house", rb_tag_id="11")
    p = w.plan(source_group_id="1", delete_source_group=True)
    assert p.offer_delete_group is None and not p.delete_groups


def test_tag_deleted_in_rekordbox_is_recreated(w: World):
    w.tag("t2", "techno")
    w.sync()
    old = w.tid("techno")
    with w.lib.session() as wr:
        wr.delete_tag(old)
    p = w.plan()
    assert any("gone" in m for m in p.warnings)
    assert [c.node for c in p.create_tags] == ["techno"]
    w.sync()
    assert w.tid("techno") != old
    assert w.genres("t2") == set()  # the owner removed it, so the leaf is gone too


def test_relocated_track_keeps_its_leaves(w: World):
    """OQ-06."""
    w.tag("t2", "tech-house")
    w.sync()
    st_ = w.lib.state
    path = st_.tracks["t2"].path
    links = st_.links.pop("t2")
    del st_.tracks["t2"]
    w.lib.add_track("t2b", "Track 2", path)
    st_.links["t2b"] = links
    p = w.sync()
    assert any("now t2b" in m for m in p.warnings)
    assert w.snap.tracks["t2b"].leaves == {"tech-house"}
    assert not p.link_adds and not p.link_removes
    assert "t2" not in w.snap.tracks


# --- properties --------------------------------------------------------------

@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(dags(), st.data())
def test_properties(graph: Graph, data):
    w = World(graph=graph, tracks=8)
    w.sync()
    nodes = list(w.graph.nodes)
    tracks = [f"t{i}" for i in range(1, 9)]
    for _ in range(data.draw(st.integers(1, 3))):  # rounds of owner edits + sync
        for tr in tracks:
            add = data.draw(st.lists(st.sampled_from(nodes), max_size=3, unique=True))
            rem = data.draw(st.lists(st.sampled_from(nodes), max_size=2, unique=True))
            w.tag(tr, *add)
            w.untag(tr, *[n for n in rem if w.tid(n) in w.lib.state.links.get(tr, ())])
        before_foreign = (copy.deepcopy(w.lib.state.groups["900"]), w.lib.state.tags["901"],
                          {t for t, ids in w.lib.state.links.items() if "901" in ids})
        p = w.plan()
        # foreign IDs never appear in a plan
        assert not ({"900", "901"} & p.owned_ids)
        for op in p.db_ops():
            assert getattr(op, "tag_id", None) not in {"900", "901"}
        # desired is always closed; leaves are an antichain
        for e in p.tracks.values():
            assert w.graph.closure(e.leaves) == e.applied
            assert w.graph.minimal(e.leaves) == e.leaves
        w.sync()
        assert (w.lib.state.groups["900"], w.lib.state.tags["901"],
                {t for t, ids in w.lib.state.links.items() if "901" in ids}) == before_foreign
        for tr in tracks:
            e = w.snap.tracks.get(tr)
            assert w.genres(tr) == (e.applied if e else set())
        # idempotent
        again = w.plan()
        assert again.is_noop and not again.implied_readds and not again.conflicts
