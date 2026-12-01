"""P3.2 YAML IO."""

from __future__ import annotations

from pathlib import Path

import pytest

from rkb_organizer.domain.graph import Graph
from rkb_organizer.domain.graph_io import GraphFile, GraphFileError

HAND = """\
# my genres — edited by hand
schema_version: 1
group_prefix: "Genre L"        # groups become "Genre L0", "Genre L1", ...
managed_groups:                # level -> rekordbox group ID; filled in by sync
  0: "987654321"
nodes:
  electronic:
    name: Electronic
    level: 0
    parents: []
    rb_tag_id: "123456789"     # null until first sync creates it
  techno:
    name: Techno
    level: 1
    parents: [electronic]
  house:
    name: House
    level: 1
    parents:
      - electronic
  tech-house:
    name: Tech House           # the best one
    level: 2
    parents: [house, techno]
"""


def test_hand_edited_file_loads():
    gf = GraphFile.loads(HAND)
    g = gf.graph
    assert g.group_prefix == "Genre L" and g.managed_groups == {0: "987654321"}
    assert g.nodes["electronic"].rb_tag_id == "123456789"
    assert g.nodes["techno"].rb_tag_id is None
    assert g.nodes["tech-house"].parents == ("house", "techno")
    assert g.closure(["tech-house"]) == {"tech-house", "house", "techno", "electronic"}


def test_round_trip_byte_identical(tmp_path: Path):
    p = tmp_path / "genres.yaml"
    p.write_text(HAND)
    GraphFile.load(p).save()
    assert p.read_text() == HAND


def test_save_changes_only_what_was_edited():
    gf = GraphFile.loads(HAND)
    gf.graph.rename("techno", "Techno (all)")
    gf.graph.set_rb_tag_id("house", "555")
    out = gf.dumps()
    expected = HAND.replace("name: Techno\n", "name: Techno (all)\n").replace(
        "      - electronic\n", "      - electronic\n    rb_tag_id: '555'\n")
    assert out == expected
    # comments survive and the new file reloads to the same graph
    assert "# the best one" in out
    assert GraphFile.loads(out).graph.nodes == gf.graph.nodes


def test_add_and_delete_nodes_and_groups():
    gf = GraphFile.loads(HAND)
    gf.graph.add_node("Minimal", 2, ["techno"], key="minimal")
    gf.graph.delete_node("tech-house")
    gf.graph.managed_groups[1] = "42"
    again = GraphFile.loads(gf.dumps()).graph
    assert again.nodes == gf.graph.nodes and again.managed_groups == {0: "987654321", 1: "42"}
    assert "minimal:\n    name: Minimal\n    level: 2\n    parents: [techno]\n" in gf.dumps()


def test_new_file(tmp_path: Path):
    g = Graph()
    g.add_node("EDM", 0, key="edm")
    gf = GraphFile.new(g)
    gf.save(tmp_path / "x" / "genres.yaml")
    assert GraphFile.load(tmp_path / "x" / "genres.yaml").graph.nodes == g.nodes


@pytest.mark.parametrize("text, line, fragment", [
    (HAND.replace("    level: 2\n", "    level: 1\n"), 21, "level rule"),
    (HAND.replace("parents: [house, techno]", "parents: [house, ghost]"), 21, "'ghost' does not exist"),
    (HAND.replace("    name: House\n", "    name: techno\n"), 16, "duplicate name"),
    (HAND.replace("  techno:\n    name: Techno\n    level: 1\n    parents: [electronic]",
                  "  techno:\n    name: Techno\n    level: 1\n    parents: [tech-house]"),
     None, "cycle: "),
    (HAND.replace("    level: 0\n", "    level: zero\n"), 9, "level must be a whole number"),
    (HAND.replace("parents: [house, techno]", "parents: [house, techno"), None, "YAML syntax"),
    (HAND.replace("    level: 0\n", "    level: 0\n    colour: red\n"), 7, "unknown field"),
])
def test_invalid_file_gives_line_numbered_error(text, line, fragment):
    with pytest.raises(GraphFileError) as e:
        GraphFile.loads(text, Path("genres.yaml"))
    probs = e.value.problems
    assert any(fragment in m for _, m in probs), probs
    if line is not None:
        assert any(ln == line and fragment in m for ln, m in probs), probs
    else:
        assert all(ln is None or ln > 0 for ln, _ in probs)
    assert str(e.value).startswith("genres.yaml")


def test_color_round_trip_and_removal():
    gf = GraphFile.loads(HAND)
    gf.graph.set_color("house", "#FF8800")
    out = gf.dumps()
    assert "    color: '#ff8800'\n" in out
    assert GraphFile.loads(out).graph.nodes["house"].color == "#ff8800"
    gf2 = GraphFile.loads(out)
    gf2.graph.set_color("house", None)
    assert gf2.dumps() == HAND


def test_bad_color_rejected():
    bad = HAND.replace("    name: House\n", "    name: House\n    color: orange\n")
    with pytest.raises(GraphFileError, match="color must look like"):
        GraphFile.loads(bad)


def test_pos_round_trip_and_removal():
    gf = GraphFile.loads(HAND)
    gf.graph.set_pos("house", (120, 34))
    out = gf.dumps()
    assert "    pos: [120, 34]\n" in out
    assert GraphFile.loads(out).graph.nodes["house"].pos == (120, 34)
    gf2 = GraphFile.loads(out)
    gf2.graph.set_pos("house", None)
    assert gf2.dumps() == HAND


def test_pin_round_trip_and_removal():
    from dataclasses import replace
    gf = GraphFile.loads(HAND)
    gf.graph.set_pos("house", (-120, -34))
    gf.graph.nodes["house"] = replace(gf.graph.nodes["house"], pin=True)
    out = gf.dumps()
    assert "    pos: [-120, -34]\n    pin: true\n" in out
    assert GraphFile.loads(out).graph.nodes["house"].pin is True
    gf2 = GraphFile.loads(out)
    gf2.graph.nodes["house"] = replace(gf2.graph.nodes["house"], pin=False, pos=None)
    assert gf2.dumps() == HAND
    with pytest.raises(GraphFileError, match="pin must be"):
        GraphFile.loads(out.replace("pin: true", "pin: yes please"))


def test_bad_pos_rejected():
    bad = HAND.replace("    name: House\n", "    name: House\n    pos: left\n")
    with pytest.raises(GraphFileError, match="pos must be"):
        GraphFile.loads(bad)


def test_bands_round_trip_and_removal():
    gf = GraphFile.loads(HAND)
    gf.graph.set_band(1, top=40, right=120)
    out = gf.dumps()
    assert "bands:\n  1: {top: 40, right: 120}\n" in out
    assert out.index("bands:") < out.index("nodes:")
    assert GraphFile.loads(out).graph.bands == {1: (40, 0, 0, 120)}
    gf2 = GraphFile.loads(out)
    gf2.graph.set_band(1)
    assert gf2.dumps() == HAND


def test_bad_bands_rejected():
    bad = HAND.replace("nodes:", "bands:\n  1: {top: -5}\nnodes:", 1)
    with pytest.raises(GraphFileError, match="bands: level 1"):
        GraphFile.loads(bad)
