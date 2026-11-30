"""P3.1 graph model + validation."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rkb_organizer.domain.graph import Graph, GraphError, Node


def sample() -> Graph:
    g = Graph()
    g.add_node("Electronic", 0, key="electronic")
    g.add_node("House", 1, ["electronic"], key="house")
    g.add_node("Techno", 1, ["electronic"], key="techno")
    g.add_node("Tech House", 2, ["house", "techno"], key="tech-house")
    g.add_node("Deep House", 2, ["house"], key="deep-house")
    return g


def test_ancestors_closure_minimal():
    g = sample()
    assert g.ancestors("tech-house") == {"house", "techno", "electronic"}
    assert g.ancestors("electronic") == set()
    assert g.closure(["tech-house"]) == {"tech-house", "house", "techno", "electronic"}
    assert g.minimal(["tech-house", "house", "electronic"]) == {"tech-house"}
    assert g.minimal(["tech-house", "deep-house", "house"]) == {"tech-house", "deep-house"}


def test_cycle_rejected_with_path():
    g = sample()
    with pytest.raises(GraphError) as e:
        g.add_edge("tech-house", "electronic")
    msg = str(e.value)
    assert msg.startswith("cycle: Electronic → ")
    assert msg.endswith("Tech House → Electronic")
    with pytest.raises(GraphError, match="cycle: House → House"):
        g.add_edge("house", "house")
    assert g.nodes["electronic"].parents == ()  # unchanged


def test_level_rule_on_edge_and_relevel():
    g = sample()
    g.add_node("Minimal", 1, key="minimal")
    with pytest.raises(GraphError, match="level rule: parent 'Minimal' .L1. must be above child 'House' .L1."):
        g.add_edge("minimal", "house")
    with pytest.raises(GraphError, match="level rule") as e:
        g.set_level("house", 2)
    # both offending edges are listed
    assert {k for k, _ in e.value.problems} == {"tech-house", "deep-house"}
    assert g.nodes["house"].level == 1


def test_unique_names_ignore_case_and_whitespace():
    g = sample()
    with pytest.raises(GraphError, match="duplicate name"):
        g.add_node("  tech   HOUSE ", 3, ["house"])
    with pytest.raises(GraphError, match="duplicate name"):
        g.rename("deep-house", "techno")


def test_missing_parent_and_bad_level_reported():
    g = Graph(nodes={
        "a": Node("a", "A", 0, ("ghost",)),
        "b": Node("b", "B", -1),
    })
    msgs = [m for _, m in g.problems()]
    assert any("parent 'ghost' does not exist" in m for m in msgs)
    assert any("level must be" in m for m in msgs)


def test_cycle_found_on_load_even_with_bad_levels():
    g = Graph(nodes={
        "a": Node("a", "A", 1, ("b",)),
        "b": Node("b", "B", 1, ("a",)),
    })
    assert any(m.startswith("cycle:") for _, m in g.problems())


def test_delete_node_reconnects_children():
    g = sample()
    g.delete_node("house")
    assert set(g.nodes["tech-house"].parents) == {"techno", "electronic"}
    assert g.nodes["deep-house"].parents == ("electronic",)
    g.validate()


def test_remove_edge_and_keys():
    g = sample()
    g.remove_edge("techno", "tech-house")
    assert g.ancestors("tech-house") == {"house", "electronic"}
    assert g.add_node("Tech-House!", 3, ["tech-house"]) == "tech-house-2"


# --- property tests ---------------------------------------------------------

@st.composite
def dags(draw):
    """Random layered DAGs: each node only gets parents at strictly lower levels."""
    n = draw(st.integers(1, 25))
    levels = [draw(st.integers(0, 4)) for _ in range(n)]
    g = Graph()
    for i, lvl in enumerate(levels):
        candidates = [f"n{j}" for j in range(i) if levels[j] < lvl]
        parents = draw(st.lists(st.sampled_from(candidates), unique=True, max_size=3)) if candidates else []
        g.add_node(f"N{i}", lvl, parents, key=f"n{i}")
    return g


@settings(max_examples=150, deadline=None)
@given(dags(), st.data())
def test_closure_is_closed_and_minimal_is_antichain(g: Graph, data):
    keys = list(g.nodes)
    sub = data.draw(st.lists(st.sampled_from(keys), unique=True, max_size=6))
    c = g.closure(sub)
    for k in c:
        assert g.ancestors(k) <= c
    m = g.minimal(sub)
    assert g.closure(m) == c
    for a in m:
        assert not (g.ancestors(a) & m)


@settings(max_examples=150, deadline=None)
@given(dags(), st.data())
def test_edges_creating_cycles_always_rejected(g: Graph, data):
    child = data.draw(st.sampled_from(list(g.nodes)))
    # any parent that is the child itself or a descendant of it would close a cycle
    bad = [k for k in g.nodes if k == child or child in g.ancestors(k)]
    parent = data.draw(st.sampled_from(bad))
    before = dict(g.nodes)
    with pytest.raises(GraphError, match="^cycle: "):
        g.add_edge(parent, child)
    assert g.nodes == before
