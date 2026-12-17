"""P4.1/P4.2 import + commit orchestration on library copies."""

from __future__ import annotations

import hashlib
import plistlib
from pathlib import Path

import pytest

from rkb_organizer import sync
from rkb_organizer.config import Paths
from rkb_organizer.domain.graph_io import GraphFile
from rkb_organizer.domain.snapshot import Snapshot, read_log
from rkb_organizer.rb import adapter
from rkb_organizer.rb.writer import LibraryWriter
from rkb_organizer.safety import compat

from .dbutil import KEY

FREE = lambda: False  # noqa: E731
BUSY = lambda: True  # noqa: E731


@pytest.fixture
def apps(tmp_path: Path) -> dict[str, Path]:
    out = {}
    for name, ver in (("rekordbox6", "6.8.8.0308"), ("rekordbox7", "7.2.14.0323")):
        app = tmp_path / "Applications" / f"{name}.app"
        (app / "Contents").mkdir(parents=True)
        with (app / "Contents" / "Info.plist").open("wb") as f:
            plistlib.dump({"CFBundleShortVersionString": ver}, f)
        out[name] = app
    return out


@pytest.fixture
def paths(live_copy: Path, tmp_path: Path, apps) -> Paths:
    p = Paths(library_dir=live_copy.parent, data_dir=tmp_path / "data")
    compat.approve(compat.take_fingerprint(p.library_dir, apps), p.compat_baseline)
    return p


@pytest.fixture
def imported(paths: Paths) -> Paths:
    graph, src = sync.propose_import(paths)
    sync.save_import(paths, graph)
    return paths


def lib_hash(p: Paths) -> dict[str, str]:
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(p.library_dir.iterdir()) if f.name.startswith("master.db")}


def state(p: Paths):
    return adapter.read_live_state(p.library_dir, KEY)


def test_import_proposal_matches_ac(paths: Paths):
    """P4.1 AC: 28 genre nodes, 7 under non-EDM without prefix, [archived]/[fx] untouched."""
    graph, src = sync.propose_import(paths)
    genres = [n for n in graph.nodes.values() if n.level == 1]
    assert len(genres) == 28
    non = [n for n in genres if n.parents == ("non-edm",)]
    assert len(non) == 7 and not any(n.name.lower().startswith("nedm") for n in non)
    sync.save_import(paths, graph)
    with pytest.raises(sync.SyncAborted):
        sync.save_import(paths, graph)
    pv = sync.preview(paths, busy=FREE)
    s = pv.state
    special = {t.id for t in s.tags.values() if t.name in ("[archived]", "[fx]")}
    assert len(special) == 2 and not (special & pv.plan.owned_ids)
    for op in pv.plan.db_ops():
        assert getattr(op, "tag_id", None) not in special


def test_preview_writes_nothing(imported: Paths, apps):
    before = lib_hash(imported)
    pv = sync.preview(imported, busy=FREE, apps=apps)
    assert pv.can_commit and pv.plan.summary()["links_added"] == 142
    assert lib_hash(imported) == before
    assert not imported.snapshot_file.exists()


def test_happy_path(imported: Paths, apps):
    pv = sync.preview(imported, busy=FREE, apps=apps)
    res = sync.commit(imported, pv.token, busy=FREE, apps=apps)
    assert res.result == "OK" and res.backup and (res.backup / "manifest.json").is_file()

    g = GraphFile.load(imported.graph_file).graph
    assert set(g.managed_groups) == {0, 1}
    assert all(n.rb_tag_id for n in g.nodes.values())
    s = state(imported)
    assert {s.groups[gid].name for gid in g.managed_groups.values()} == {"Genre L0", "Genre L1"}
    edm = g.nodes["edm"].rb_tag_id
    assert sum(1 for ids in s.links.values() if edm in ids) == 101
    assert s.tags[g.nodes["kpop"].rb_tag_id].name == "kpop"
    assert s.group_by_name("Genre") is not None  # still holds [archived], [fx]

    snap = Snapshot.load(imported.snapshot_file).get()
    assert len(snap.tracks) == 136 and set(snap.nodes) == set(g.nodes)
    assert [e["result"] for e in read_log(imported.sync_log)] == ["OK"]

    again = sync.preview(imported, busy=FREE, apps=apps)
    assert again.plan.is_noop and not again.can_commit
    noop = sync.commit(imported, again.token, busy=FREE, apps=apps)
    assert noop.result == "NOOP" and noop.backup is None


def test_owner_edit_then_second_sync(imported: Paths, apps):
    pv = sync.preview(imported, busy=FREE, apps=apps)
    sync.commit(imported, pv.token, busy=FREE, apps=apps)
    g = GraphFile.load(imported.graph_file).graph
    # owner adds a genre in the app and puts one track under it in rekordbox
    gf = GraphFile.load(imported.graph_file)
    gf.graph.add_node("house", 1, ["edm"], key="house")
    gf.graph.set_level("tech-house", 2)
    gf.graph.add_edge("house", "tech-house")
    gf.save()
    pv2 = sync.preview(imported, busy=FREE, apps=apps)
    assert pv2.plan.summary()["groups_created"] == 1 and pv2.plan.summary()["tags_created"] == 1
    sync.commit(imported, pv2.token, busy=FREE, apps=apps)
    g = GraphFile.load(imported.graph_file).graph
    s = state(imported)
    house, th = g.nodes["house"].rb_tag_id, g.nodes["tech-house"].rb_tag_id
    th_tracks = {t for t, ids in s.links.items() if th in ids}
    assert len(th_tracks) == 24
    assert all(house in s.links[t] for t in th_tracks)
    assert s.tags[th].group_id == g.managed_groups[2]


def test_plan_changed_since_preview_aborts(imported: Paths, apps):
    pv = sync.preview(imported, busy=FREE, apps=apps)
    # rekordbox was opened in between and the owner tagged something
    s = state(imported)
    track = next(t for t in sorted(s.tracks) if t not in s.links)
    tag = next(t.id for t in s.tags.values() if t.name == "tech house")
    with LibraryWriter.session(imported.library_dir / "master.db", KEY) as w:
        w.add_link(track, tag)
    before = lib_hash(imported)
    with pytest.raises(sync.SyncAborted, match="changed since the preview"):
        sync.commit(imported, pv.token, busy=FREE, apps=apps)
    assert lib_hash(imported) == before
    assert not imported.backups_dir.exists()
    assert read_log(imported.sync_log)[-1]["result"] == "ABORTED"


def test_verify_failure_auto_restores(imported: Paths, apps, monkeypatch):
    pv = sync.preview(imported, busy=FREE, apps=apps)
    before = lib_hash(imported)
    graph_before = imported.graph_file.read_text()

    def bad_verify(*a, **k):
        raise sync.SyncError("injected")

    monkeypatch.setattr(sync, "verify_sync", bad_verify)
    with pytest.raises(sync.SyncFailed, match="injected"):
        sync.commit(imported, pv.token, busy=FREE, apps=apps)
    assert lib_hash(imported) == before
    assert imported.graph_file.read_text() == graph_before
    assert not imported.snapshot_file.exists()
    e = read_log(imported.sync_log)[-1]
    assert e["result"] == "FAILED" and e["restored_from"] == e["backup"]


def test_error_inside_transaction_leaves_library_unchanged(imported: Paths, apps, monkeypatch):
    pv = sync.preview(imported, busy=FREE, apps=apps)
    before = state(imported)
    from rkb_organizer.domain import apply as apply_mod

    real = apply_mod.apply_plan

    def explode(plan, w, g, *rest):
        real(plan, w, g, *rest)
        raise RuntimeError("disk full")

    monkeypatch.setattr(sync, "apply_plan", explode)
    with pytest.raises(sync.SyncFailed):
        sync.commit(imported, pv.token, busy=FREE, apps=apps)
    after = state(imported)
    assert (after.tags, after.groups, after.links) == (before.tags, before.groups, before.links)


def test_refuses_while_rekordbox_runs(imported: Paths, apps):
    pv = sync.preview(imported, busy=BUSY, apps=apps)
    assert pv.busy and not pv.can_commit
    before = lib_hash(imported)
    with pytest.raises(sync.SyncAborted, match="running"):
        sync.commit(imported, pv.token, busy=BUSY, apps=apps)
    assert lib_hash(imported) == before and not imported.backups_dir.exists()


def test_refuses_when_read_only(imported: Paths, apps):
    imported.compat_baseline.unlink()
    pv = sync.preview(imported, busy=FREE, apps=apps)
    assert not pv.can_commit
    with pytest.raises(sync.SyncAborted, match="read-only"):
        sync.commit(imported, pv.token, busy=FREE, apps=apps)


def test_blocked_plan_refused(imported: Paths, apps):
    pv = sync.preview(imported, busy=FREE, apps=apps)
    sync.commit(imported, pv.token, busy=FREE, apps=apps)
    g = GraphFile.load(imported.graph_file).graph
    tid = g.nodes["trance"].rb_tag_id
    with LibraryWriter.session(imported.library_dir / "master.db", KEY) as w:
        w.rename(tid, "renamed in rekordbox")
    pv2 = sync.preview(imported, busy=FREE, apps=apps)
    assert pv2.plan.blocked and not pv2.can_commit
    with pytest.raises(sync.SyncAborted, match="conflict"):
        sync.commit(imported, pv2.token, busy=FREE, apps=apps)
    opts = sync.SyncOptions(name_choices={"trance": "rekordbox"})
    pv3 = sync.preview(imported, opts, busy=FREE, apps=apps)
    sync.commit(imported, pv3.token, opts, busy=FREE, apps=apps)
    assert GraphFile.load(imported.graph_file).graph.nodes["trance"].name == "renamed in rekordbox"


def test_no_taxonomy_yet(paths: Paths):
    with pytest.raises(sync.SyncAborted, match="import"):
        sync.preview(paths, busy=FREE)


def test_cli_preview_matches_planner(imported: Paths, monkeypatch, capsys):
    """P4.3."""
    from rkb_organizer import cli

    monkeypatch.setenv("RKB_LIBRARY_DIR", str(imported.library_dir))
    monkeypatch.setenv("RKB_DATA_DIR", str(imported.data_dir))
    before = lib_hash(imported)
    assert cli.main(["sync"]) == 0
    out = capsys.readouterr().out
    pv = sync.preview(imported)
    for k, v in pv.plan.summary().items():
        assert f"  {k:<16} {v}\n" in out
    assert f"token: {pv.token}" in out
    assert cli.main(["sync", "--commit"]) == 0  # no --yes: dry run
    assert "dry run" in capsys.readouterr().out
    assert lib_hash(imported) == before
