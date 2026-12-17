"""R-SYNC-12: genre playlists (layout, ownership, rules, XML, writer, sync)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from rkb_organizer import sync
from rkb_organizer.config import Paths, save_settings
from rkb_organizer.domain.graph import Graph
from rkb_organizer.domain.playlists import conditions_for
from rkb_organizer.domain.snapshot import Snapshot
from rkb_organizer.rb import adapter
from rkb_organizer.rb.models import (OP_CONTAINS, OP_NOT_CONTAINS, PL_FOLDER, PL_SMART, ROOT_PARENT,
                                     Playlist, pl_owner_key, smart_list_xml)
from rkb_organizer.rb.playlist_xml import (PlaylistXmlError, XmlChange, apply_changes, hex_id,
                                           listed)
from rkb_organizer.rb.writer import OwnershipError, WriteError

from .dbutil import KEY
from .test_contract import backend  # noqa: F401  (fixture)
from .test_planner import World
from .test_sync import FREE, apps, imported, paths  # noqa: F401  (fixtures)

EDM, NORMIE = "500", "600"


def graph() -> Graph:
    g = Graph()
    g.add_node("EDM", 0, key="edm")
    g.add_node("Non-EDM", 0, key="non-edm")
    g.add_node("House", 1, ["edm"], key="house")
    g.add_node("Electro", 1, ["edm"], key="electro")
    g.add_node("Pop", 1, ["non-edm"], key="pop")
    g.add_node("Tech House", 2, ["house"], key="tech-house")
    g.add_node("Electro House", 2, ["house", "electro"], key="electro-house")
    g.add_node("Electro Pop", 2, ["pop", "edm"], key="electro-pop")
    return g


def world() -> World:
    w = World(graph())
    pl = w.lib.state.playlists
    pl[EDM] = Playlist(EDM, "EDM", PL_FOLDER, ROOT_PARENT, 6)
    pl[NORMIE] = Playlist(NORMIE, "Normie Shit", PL_FOLDER, ROOT_PARENT, 7)
    pl["501"] = Playlist("501", "Trap", PL_SMART, EDM, 1,
                         '<NODE Id="501" LogicalOperator="1" AutomaticUpdate="0"><CONDITION '
                         'PropertyName="comments" Operator="1" ValueUnit="" ValueLeft="trap" '
                         'ValueRight=""/></NODE>')
    pl["502"] = Playlist("502", "genre switch", 0, EDM, 3)
    return w


ON = {"genre_playlists": True, "playlist_folders": {"edm": EDM, "non-edm": NORMIE}}


def tree(w: World, parent: str) -> list:
    """[(seq, name, kind, children...)] under `parent`, by seq."""
    pls = w.lib.state.playlists
    out = []
    for p in sorted((p for p in pls.values() if p.parent_id == parent), key=lambda p: p.seq or 0):
        kind = {PL_FOLDER: "folder", PL_SMART: "smart"}.get(p.attribute, "list")
        out.append((p.seq, p.name, kind, tree(w, p.id)) if kind == "folder" else (p.seq, p.name, kind))
    return out


def by_name(w: World, name: str, parent: str | None = None) -> Playlist:
    hits = [p for p in w.lib.state.playlists.values()
            if p.name == name and (parent is None or p.parent_id == parent)]
    assert len(hits) == 1, hits
    return hits[0]


# --- rules -----------------------------------------------------------------------

def test_rules_exclude_only_unrelated_longer_tokens():
    g = graph()
    assert conditions_for(g, "electro") == ((OP_CONTAINS, "#Electro"),
                                            (OP_NOT_CONTAINS, "#ElectroPop"))
    # Electro House is a subgenre of Electro, so its tracks belong in Electro anyway
    assert conditions_for(g, "house") == ((OP_CONTAINS, "#House"),)
    assert conditions_for(g, "edm") == ((OP_CONTAINS, "#EDM"),)


def test_smart_list_xml_matches_rekordbox_form():
    assert smart_list_xml("7", ((OP_CONTAINS, "#R&B"),)) == (
        '<NODE Id="7" LogicalOperator="1" AutomaticUpdate="0"><CONDITION PropertyName="comments" '
        'Operator="8" ValueUnit="" ValueLeft="#R&amp;B" ValueRight=""/></NODE>')


# --- layout ------------------------------------------------------------------------

def test_layout_in_owner_folders_with_duplicates():
    w = world()
    w.sync(**ON)
    assert tree(w, EDM) == [
        (1, "Trap", "smart"),                    # the owner's own, untouched
        (3, "genre switch", "list"),
        (4, "All EDM", "smart"),                 # ours start after the owner's highest seq
        (5, "Electro", "folder", [
            (1, "All Electro", "smart"),
            (2, "Electro House", "smart")]),
        (6, "Electro Pop", "smart"),
        (7, "House", "folder", [
            (1, "All House", "smart"),
            (2, "Electro House", "smart"),       # two parents: under both
            (3, "Tech House", "smart")]),
    ]
    assert tree(w, NORMIE) == [
        (1, "All Non-EDM", "smart"),
        (2, "Pop", "folder", [(1, "All Pop", "smart"), (2, "Electro Pop", "smart")]),
    ]
    house = by_name(w, "House")
    assert by_name(w, "All House").smart_list == smart_list_xml(
        by_name(w, "All House").id, ((OP_CONTAINS, "#House"),))
    assert by_name(w, "Tech House", house.id).smart_list.count("#TechHouse") == 1
    assert w.plan(**ON).is_noop
    assert len(w.snap.playlists) == 13


def test_unmapped_top_genre_gets_its_own_folder():
    w = world()
    w.sync(genre_playlists=True, playlist_folders={"edm": EDM})
    top = [t for t in tree(w, ROOT_PARENT)]
    assert top[-1][:3] == (8, "Non-EDM", "folder")
    assert [x[1] for x in top[-1][3]] == ["All Non-EDM", "Pop"]
    # switching it to the owner's folder moves the contents and removes the app's folder
    p = w.sync(**ON)
    assert [d.name for d in p.delete_playlists] == ["Non-EDM"]
    assert [x[1] for x in tree(w, NORMIE)] == ["All Non-EDM", "Pop"]
    assert w.plan(**ON).is_noop


def test_owner_rows_are_never_touched():
    w = world()
    before = {k: v for k, v in w.lib.state.playlists.items()}
    p = w.sync(**ON)
    for op in p.update_playlists + p.delete_playlists:
        assert op.playlist_id not in before
    for k, v in before.items():
        assert w.lib.state.playlists[k] == v
    with w.lib.session(set(p.owned_ids)) as wr:
        with pytest.raises(OwnershipError):
            wr.update_playlist("501", name="x")
        with pytest.raises(OwnershipError):
            wr.delete_playlist("502")


def test_rename_genre_renames_playlist_and_rule():
    w = world()
    w.sync(**ON)
    w.graph.rename("tech-house", "Tek House")
    p = w.sync(**ON)
    assert {(u.old_name, u.name) for u in p.update_playlists if u.name} == {("Tech House", "Tek House")}
    assert "#TekHouse" in by_name(w, "Tek House").smart_list
    assert w.plan(**ON).is_noop


def test_edits_in_rekordbox_are_put_back_and_deleted_ones_made_again():
    w = world()
    w.sync(**ON)
    pl = w.lib.state.playlists
    th = by_name(w, "Tech House")
    pl[th.id] = Playlist(th.id, "mine now", th.attribute, th.parent_id, th.seq, "<NODE/>")
    gone = by_name(w, "All Pop")
    del pl[gone.id]
    p = w.plan(**ON)
    assert [u.name for u in p.update_playlists] == ["Tech House"]
    assert [c.name for c in p.create_playlists] == ["All Pop"]
    assert any("All Pop" in x and "deleted in rekordbox" in x for x in p.warnings)
    w.sync(**ON)
    assert w.plan(**ON).is_noop


def test_leaf_becomes_folder_and_removed_genre_goes():
    w = world()
    w.sync(**ON)
    w.graph.add_node("Deep Tech", 3, ["tech-house"], key="deep-tech")
    w.graph.delete_node("electro-pop")
    p = w.sync(**ON)
    # Pop lost its only subgenre, so its folder becomes a plain playlist again
    assert sorted(d.name for d in p.delete_playlists) == \
        ["All Pop", "Electro Pop", "Electro Pop", "Pop", "Tech House"]
    assert by_name(w, "Pop").attribute == PL_SMART
    house = by_name(w, "House")
    th = by_name(w, "Tech House", house.id)
    assert th.attribute == PL_FOLDER
    assert [x[1] for x in tree(w, th.id)] == ["All Tech House", "Deep Tech"]
    assert w.plan(**ON).is_noop


def test_turning_off_removes_ours_only():
    w = world()
    w.sync(**ON)
    p = w.sync(genre_playlists=False)
    assert len(p.delete_playlists) == 13
    assert set(w.lib.state.playlists) == {EDM, NORMIE, "501", "502"}
    assert w.snap.playlists == {}
    assert w.plan(genre_playlists=False).is_noop


def test_folder_with_owner_playlist_inside_is_kept():
    w = world()
    w.sync(**ON)
    house = by_name(w, "House")
    w.lib.state.playlists["777"] = Playlist("777", "my house picks", 0, house.id, 9)
    p = w.sync(genre_playlists=False)
    assert house.id in w.lib.state.playlists and "777" in w.lib.state.playlists
    assert any("House" in x and "kept" in x for x in p.warnings)
    assert w.plan(genre_playlists=False).is_noop


def test_chosen_folder_gone_warns_and_skips():
    w = world()
    del w.lib.state.playlists[NORMIE]
    p = w.plan(**ON)
    assert any("Non-EDM" in x and "gone" in x for x in p.warnings)
    assert all(not c.where.startswith("Normie") for c in p.create_playlists)


def test_snapshot_round_trip_keeps_playlists():
    w = world()
    w.sync(**ON)
    s = Snapshot()
    s.put(w.snap)
    back = Snapshot.loads(s.dumps()).get()
    assert back.playlists == w.snap.playlists


# --- masterPlaylists6.xml -------------------------------------------------------------

XML = ('<?xml version="1.0" encoding="UTF-8"?>\r\n\r\n<MASTER_PLAYLIST Version="3.0.0" AutomaticSync="0">\r\n'
       '  <PRODUCT Name="rekordbox" Version="6.8.8" Company="Pioneer DJ"/>\r\n  <PLAYLISTS>\r\n'
       '    <NODE Id="1CFFA2AC" ParentId="0" Attribute="1" Timestamp="1797458976541" Lib_Type="0" CheckType="0"/>\r\n'
       '    <NODE Id="681631E5" ParentId="1CFFA2AC" Attribute="4" Timestamp="1797458994571" Lib_Type="0" CheckType="0"/>\r\n'
       '  </PLAYLISTS>\r\n</MASTER_PLAYLIST>\r\n')


def test_xml_add_update_remove_keeps_other_lines():
    out = apply_changes(XML, [XmlChange("add", "4096", "486515372", 4, 5),
                              XmlChange("add", "4097", "root", 1, 6)])
    assert out.startswith(XML.split("  </PLAYLISTS>")[0])          # untouched up to the end
    assert '    <NODE Id="1000" ParentId="1CFFA2AC" Attribute="4" Timestamp="5" Lib_Type="0" ' \
           'CheckType="0"/>\r\n' in out
    assert listed(out)["1001"] == ("0", 1)
    out2 = apply_changes(out, [XmlChange("update", "4096", "4097", 4, 9), XmlChange("remove", "4097")])
    assert listed(out2)["1000"] == ("1001", 4) and "1001" not in listed(out2)
    assert apply_changes(out2, [XmlChange("remove", "4096")]) == XML
    with pytest.raises(PlaylistXmlError):
        apply_changes(XML, [XmlChange("add", str(0x681631E5), "root", 4, 1)])


def test_xml_empty_list_opens_up():
    empty = '<?xml version="1.0"?>\n<MASTER_PLAYLIST>\n  <PLAYLISTS/>\n</MASTER_PLAYLIST>\n'
    out = apply_changes(empty, [XmlChange("add", "255", "root", 1, 1)])
    assert listed(out) == {"FF": ("0", 1)}
    assert hex_id("root") == "0" and hex_id("255") == "FF"


# --- writer contract (fake + real) -------------------------------------------------------

def test_playlist_writer_contract(backend):  # noqa: F811
    s0 = backend.read()
    foreign = next(iter(s0.playlists), None)
    owned: set[str] = set()
    with backend.session(owned) as w:
        f = w.create_playlist("ZZ genres", ROOT_PARENT, 99)
        p = w.create_playlist("ZZ house", f, 1, ((OP_CONTAINS, "#House"),))
        with pytest.raises(WriteError):
            w.create_playlist("bad", p, 1, ((OP_CONTAINS, "#X"),))     # parent not a folder
        w.update_playlist(p, name="ZZ House", seq=2, conditions=((OP_CONTAINS, "#Techno"),))
        assert [c.op for c in w.xml_changes] == ["add", "add", "update"]
    assert pl_owner_key(f) in owned and pl_owner_key(p) in owned
    s1 = backend.read()
    assert s1.playlists[f] == Playlist(f, "ZZ genres", PL_FOLDER, ROOT_PARENT, 99, None)
    assert s1.playlists[p] == Playlist(p, "ZZ House", PL_SMART, f, 2,
                                       smart_list_xml(p, ((OP_CONTAINS, "#Techno"),)))
    assert s1.local_update_count > s0.local_update_count
    with backend.session(owned) as w:
        with pytest.raises(WriteError):
            w.delete_playlist(f)                 # not empty
        if foreign:
            with pytest.raises(OwnershipError):
                w.update_playlist(foreign, name="x")
        w.delete_playlist(p)
        w.delete_playlist(f)
    s2 = backend.read()
    assert f not in s2.playlists and p not in s2.playlists
    assert {k: v for k, v in s2.playlists.items()} == s0.playlists


# --- end to end on a library copy -----------------------------------------------------------

def write_xml(p: Paths) -> Path:
    """A masterPlaylists6.xml matching the copy's djmdPlaylist, as rekordbox keeps it."""
    s = adapter.read_live_state(p.library_dir, KEY)
    lines = [f'    <NODE Id="{hex_id(x.id)}" ParentId="{hex_id(x.parent_id)}" Attribute="{x.attribute}" '
             f'Timestamp="1" Lib_Type="0" CheckType="0"/>' for x in s.playlists.values()]
    text = ('<?xml version="1.0" encoding="UTF-8"?>\r\n\r\n<MASTER_PLAYLIST Version="3.0.0" '
            'AutomaticSync="0">\r\n  <PRODUCT Name="rekordbox" Version="6.8.8" Company="Pioneer DJ"/>'
            '\r\n  <PLAYLISTS>\r\n' + "".join(ln + "\r\n" for ln in lines) +
            '  </PLAYLISTS>\r\n</MASTER_PLAYLIST>\r\n')
    path = p.library_dir / adapter.PLAYLIST_XML
    path.write_bytes(text.encode())
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_sync_writes_playlists_and_xml_then_removes_them(imported: Paths, apps):  # noqa: F811
    xml = write_xml(imported)
    original = xml.read_bytes()
    before = adapter.read_live_state(imported.library_dir, KEY)
    save_settings(imported, {"genre_playlists": True})
    pv = sync.preview(imported, busy=FREE, apps=apps)
    n = len(pv.plan.create_playlists)
    assert n > 0 and pv.plan.summary()["playlists_created"] == n
    r = sync.commit(imported, pv.token, busy=FREE, apps=apps)
    assert r.result == "OK"
    assert (r.backup / adapter.PLAYLIST_XML).read_bytes() == original
    after = adapter.read_live_state(imported.library_dir, KEY)
    new = after.playlists.keys() - before.playlists.keys()
    assert len(new) == n
    assert all(after.playlists[k] == v for k, v in before.playlists.items())
    have = listed(xml.read_text())
    for k in new:
        assert have[hex_id(k)] == (hex_id(after.playlists[k].parent_id), after.playlists[k].attribute)
    snap = Snapshot.load(imported.snapshot_file).get()
    assert {e.id for e in snap.playlists.values()} == new
    assert sync.preview(imported, busy=FREE, apps=apps).plan.is_noop

    save_settings(imported, {"genre_playlists": False})
    pv = sync.preview(imported, busy=FREE, apps=apps)
    assert len(pv.plan.delete_playlists) == n
    assert sync.commit(imported, pv.token, busy=FREE, apps=apps).result == "OK"
    assert xml.read_bytes() == original
    assert adapter.read_live_state(imported.library_dir, KEY).playlists == before.playlists


def test_failed_sync_restores_playlist_xml(imported: Paths, apps, monkeypatch):  # noqa: F811
    xml = write_xml(imported)
    want = digest(xml)
    save_settings(imported, {"genre_playlists": True})
    pv = sync.preview(imported, busy=FREE, apps=apps)

    def bad_verify(*a, **k):
        raise sync.SyncError("injected")

    monkeypatch.setattr(sync, "verify_sync", bad_verify)
    with pytest.raises(sync.SyncFailed):
        sync.commit(imported, pv.token, busy=FREE, apps=apps)
    assert digest(xml) == want


def test_folder_choices_lists_owner_folders(imported: Paths):  # noqa: F811
    d = sync.playlist_folder_choices(imported)
    assert d["roots"] and all({"key", "name"} <= set(r) for r in d["roots"])
    st = adapter.read_live_state(imported.library_dir, KEY)
    assert {f["id"] for f in d["folders"]} == {p.id for p in st.playlists.values()
                                               if p.attribute == PL_FOLDER}
