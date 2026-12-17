"""R-SYNC-11: genres in the track's Comments (unit, planner, contract, sync, API)."""

from __future__ import annotations

from pathlib import Path

import pytest

from rkb_organizer import sync
from rkb_organizer.config import Paths, load_settings, save_settings
from rkb_organizer.domain.comments import SEP, genre_list, genre_token, plan_comment
from rkb_organizer.domain.snapshot import Snapshot, TaxonomySnapshot, TrackEntry
from rkb_organizer.rb.writer import WriteError

from .dbutil import rows
from .test_contract import backend  # noqa: F401  (fixture)
from .test_graph import sample
from .test_planner import World
from .test_sync import FREE, apps, imported, paths  # noqa: F401  (fixtures)

# --- plan_comment ----------------------------------------------------------------


def test_genre_list_most_specific_first():
    assert genre_list(sample(), {"tech-house", "house", "techno", "electronic"}) == \
        "#TechHouse #House #Techno #Electronic"


def test_genre_token_is_one_word():
    assert genre_token("Melodic Bass") == "#MelodicBass"
    assert genre_token("Drum & Bass") == "#DrumAndBass"
    assert genre_token("Hip-Hop/Rap/R&B") == "#HipHopRapRAndB"
    assert genre_token("UK Garage") == "#UKGarage"
    assert genre_token("non-EDM") == "#NonEDM"


def test_one_word_tokens_keep_search_exact():
    """research §10: searching "#MelodicBass" must not find Melodic Trap or Bass House."""
    g = sample()
    g.add_node("Melodic Trap", 2, ["house"], key="melodic-trap")
    g.add_node("Bass House", 2, ["house"], key="bass-house")
    only = genre_list(g, {"melodic-trap", "bass-house"})
    assert only == "#BassHouse #MelodicTrap"
    assert "#MelodicBass" not in only and "#House" not in only
    assert "#House" in genre_list(g, g.closure(["bass-house"]))


def test_empty_comment_gets_just_the_list():
    r = plan_comment("", None, "House, EDM")
    assert (r.new, r.suffix, r.edited) == ("House, EDM", "House, EDM", False)


def test_owner_comment_is_kept_in_front():
    r = plan_comment("8 before E-A ", None, "House, EDM")
    assert r.new == "8 before E-A | House, EDM" and r.suffix == SEP + "House, EDM"


def test_replace_and_remove_only_our_part():
    r = plan_comment("cue | House, EDM", " | House, EDM", "Tech House, House, EDM")
    assert r.new == "cue | Tech House, House, EDM"
    r = plan_comment("cue | House, EDM", " | House, EDM", "")
    assert (r.new, r.suffix) == ("cue", None)
    r = plan_comment("House, EDM", "House, EDM", "")
    assert (r.new, r.suffix) == ("", None)


def test_edited_suffix_is_left_alone():
    r = plan_comment("cue | House, EDM (great)", " | House, EDM", "Techno")
    assert r.edited and r.new == "cue | House, EDM (great)" and r.suffix == " | House, EDM"


def test_vanished_suffix_is_added_again():
    r = plan_comment("reloaded from file", " | House, EDM", "House, EDM")
    assert r.new == "reloaded from file | House, EDM" and not r.edited


# --- planner ---------------------------------------------------------------------


def comment(w: World, t: str) -> str:
    return w.lib.state.tracks[t].comment


def test_planner_on_off_toggle():
    w = World()
    w.sync()
    w.tag("t1", "tech-house")
    w.tag("t2", "deep-house")
    w.lib.state.tracks["t2"] = w.lib.state.tracks["t2"].__class__("t2", "Track 2", "/music/2.mp3", "my cue")
    w.sync()
    assert comment(w, "t1") == "" and not w.plan(genre_comments=True).is_noop

    p = w.sync(genre_comments=True)
    assert p.summary()["comments_changed"] == 2
    assert comment(w, "t1") == "#TechHouse #House #Techno #Electronic"
    assert comment(w, "t2") == "my cue | #DeepHouse #House #Electronic"
    assert comment(w, "t3") == ""
    assert w.plan(genre_comments=True).is_noop

    # a genre change rewrites the list
    w.tag("t1", "deep-house")
    w.sync(genre_comments=True)
    assert comment(w, "t1") == "#DeepHouse #TechHouse #House #Techno #Electronic"

    # off: every list comes off, the owner's text stays
    p = w.sync(genre_comments=False)
    assert p.summary()["comments_changed"] == 2
    assert comment(w, "t1") == "" and comment(w, "t2") == "my cue"
    assert w.plan(genre_comments=False).is_noop
    assert not any(e.comment for e in w.snap.tracks.values())


def test_planner_warns_on_edited_list_and_untagged_track_loses_it():
    w = World()
    w.sync()
    w.tag("t1", "house")
    w.tag("t2", "techno")
    w.sync(genre_comments=True)
    t = w.lib.state.tracks["t1"]
    w.lib.state.tracks["t1"] = t.__class__(t.id, t.title, t.path, "#House #Electronic (check)")
    w.untag("t2", "techno", "electronic")
    p = w.plan(genre_comments=True)
    assert [c.track for c in p.comments] == ["t2"]
    assert any("t1" in x and "edited" in x for x in p.warnings)
    w.sync(genre_comments=True)
    assert comment(w, "t2") == ""


def test_snapshot_round_trip_keeps_comment():
    s = Snapshot()
    s.put(TaxonomySnapshot(tracks={"1": TrackEntry(frozenset({"a"}), frozenset({"a"}), "/x", " | A"),
                                   "2": TrackEntry(frozenset({"a"}), frozenset({"a"}), "/y")}))
    back = Snapshot.loads(s.dumps()).get()
    assert back.tracks["1"].comment == " | A" and back.tracks["2"].comment is None
    assert '"comment"' in s.dumps() and s.dumps().count('"comment"') == 1


# --- writer contract (fake and real) ---------------------------------------------


def test_set_comment_contract(backend):  # noqa: F811
    s0 = backend.read()
    tr = sorted(s0.tracks)[0]
    old = s0.tracks[tr].comment
    with backend.session(set()) as w:
        w.set_comment(tr, old, old + " | House")
    assert backend.read().tracks[tr].comment == old + " | House"
    with pytest.raises(WriteError):
        with backend.session(set()) as w:
            w.set_comment(tr, "not what it says", "x")
    with pytest.raises(WriteError):
        with backend.session(set()) as w:
            w.set_comment("no-such-track", "", "x")
    assert backend.read().tracks[tr].comment == old + " | House"


# --- sync on a library copy ------------------------------------------------------


def content(p: Paths) -> dict[str, tuple]:
    db = p.library_dir / "master.db"
    cols = [r[1] for r in rows(db, "PRAGMA table_info(djmdContent)")]
    return {str(r[0]): dict(zip(cols, r)) for r in rows(db, "SELECT * FROM djmdContent")}


def test_sync_on_then_off_changes_only_comments(imported: Paths, apps):  # noqa: F811
    pv = sync.preview(imported, busy=FREE, apps=apps)
    sync.commit(imported, pv.token, busy=FREE, apps=apps)
    before = content(imported)

    save_settings(imported, {"genre_comments": True})
    pv = sync.preview(imported, busy=FREE, apps=apps)
    changed = {c.track for c in pv.plan.comments}
    assert len(changed) == 136 and pv.can_commit
    res = sync.commit(imported, pv.token, busy=FREE, apps=apps)
    assert res.result == "OK"
    on = content(imported)
    snap = Snapshot.load(imported.snapshot_file).get()
    for t, row in on.items():
        b = before[t]
        if t not in changed:
            assert row == b
            continue
        assert {k for k in row if row[k] != b[k]} <= {"Commnt", "rb_local_usn", "updated_at"}
        assert row["Commnt"].startswith(b["Commnt"].rstrip())
        assert snap.tracks[t].comment and row["Commnt"].endswith(snap.tracks[t].comment)
        if b["Commnt"].strip():
            assert SEP in row["Commnt"]
    assert sync.preview(imported, busy=FREE, apps=apps).plan.is_noop

    save_settings(imported, {"genre_comments": False})
    pv = sync.preview(imported, busy=FREE, apps=apps)
    assert {c.track for c in pv.plan.comments} == changed
    sync.commit(imported, pv.token, busy=FREE, apps=apps)
    off = content(imported)
    for t in changed:
        assert off[t]["Commnt"] == before[t]["Commnt"].rstrip()
    assert not any(e.comment for e in Snapshot.load(imported.snapshot_file).get().tracks.values())


def test_toggling_after_preview_aborts_commit(imported: Paths, apps):  # noqa: F811
    pv = sync.preview(imported, busy=FREE, apps=apps)
    sync.commit(imported, pv.token, busy=FREE, apps=apps)
    save_settings(imported, {"genre_comments": True})
    pv = sync.preview(imported, busy=FREE, apps=apps)
    save_settings(imported, {"genre_comments": False})
    with pytest.raises(sync.SyncAborted):
        sync.commit(imported, pv.token, busy=FREE, apps=apps)


def test_settings_defaults_and_bad_file(tmp_path: Path):
    p = Paths(tmp_path / "lib", tmp_path / "data")
    off = {"genre_comments": False, "genre_playlists": False, "playlist_folders": {}}
    assert load_settings(p) == off
    p.data_dir.mkdir()
    p.settings_file.write_text("{broken")
    assert load_settings(p) == off
    on = {**off, "genre_comments": True}
    assert save_settings(p, {"genre_comments": True, "other": 1}) == on
    assert load_settings(p) == on
