"""R-IMP-1/1a import proposal, on the library fixture."""

from __future__ import annotations

from pathlib import Path

from rkb_organizer.domain.importer import propose_graph
from rkb_organizer.rb import adapter
from rkb_organizer.rb.models import LibraryState

from .dbutil import KEY


def test_proposal_on_fixture(live_copy: Path):
    state = adapter.read_state(live_copy, KEY)
    g, src = propose_graph(state)
    assert src == state.group_by_name("Genre").id
    names = {n.name for n in g.nodes.values()}
    assert {"EDM", "non-EDM", "kpop", "tech house", "skrillex"} <= names
    assert not names & {"[fx]", "[archived]"} and not any(n.startswith("nEDM") for n in names)
    assert g.nodes["kpop"].parents == ("non-edm",) and g.nodes["tech-house"].parents == ("edm",)
    assert g.nodes["kpop"].rb_tag_id == next(t.id for t in state.tags.values() if t.name == "nEDM - kpop")
    assert len(g.nodes) == 2 + 28


def test_no_genre_group():
    g, src = propose_graph(LibraryState())
    assert src is None and not g.nodes
