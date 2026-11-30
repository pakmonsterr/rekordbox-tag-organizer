"""P3.4 snapshot + sync log."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from rkb_organizer.domain import graph_io
from rkb_organizer.domain.snapshot import (
    NodeEntry,
    Snapshot,
    TaxonomySnapshot,
    TrackEntry,
    append_log,
    read_log,
)


def snap(n: int) -> Snapshot:
    s = Snapshot()
    s.put(TaxonomySnapshot(
        f"2026-11-30T00:00:0{n}Z",
        {"house": NodeEntry("11", "House", ("electronic",))},
        {"t1": TrackEntry(frozenset({"house"}), frozenset({"house", "electronic"}), "/m/1.mp3")},
    ))
    return s


def test_round_trip_and_per_taxonomy_keys(tmp_path: Path):
    p = tmp_path / "snapshot.json"
    s = snap(1)
    s.put(TaxonomySnapshot(), "vibe")
    s.save(p)
    back = Snapshot.load(p)
    assert back == s
    assert set(back.taxonomies) == {"genre", "vibe"}
    assert Snapshot.load(tmp_path / "missing.json") == Snapshot()


def test_crash_between_temp_write_and_rename_keeps_old_file(tmp_path: Path, monkeypatch):
    p = tmp_path / "snapshot.json"
    snap(1).save(p)
    good = p.read_text()

    def boom(src, dst):
        raise OSError("power cut")

    monkeypatch.setattr(graph_io.os, "replace", boom)
    with pytest.raises(OSError):
        snap(2).save(p)
    assert p.read_text() == good
    assert Snapshot.load(p) == snap(1)
    assert [f.name for f in tmp_path.iterdir()] == ["snapshot.json"]  # no temp left behind


def test_genres_yaml_save_is_atomic_too(tmp_path: Path, monkeypatch):
    p = tmp_path / "genres.yaml"
    gf = graph_io.GraphFile.new()
    gf.graph.add_node("EDM", 0, key="edm")
    gf.save(p)
    good = p.read_text()
    gf.graph.add_node("Pop", 0, key="pop")
    monkeypatch.setattr(graph_io.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(OSError):
        gf.save()
    assert p.read_text() == good


def test_sync_log_appends_and_skips_torn_line(tmp_path: Path):
    log = tmp_path / "logs" / "sync.jsonl"
    append_log(log, {"result": "OK", "n": 1})
    append_log(log, {"result": "FAILED", "n": 2})
    with log.open("a") as f:
        f.write('{"result": "OK", "n": 3')  # crash mid-append
    assert [e["n"] for e in read_log(log)] == [1, 2]
    append_log(log, {"result": "OK", "n": 4})
    # the torn line glued to the next entry is skipped, later entries still readable
    assert [e["n"] for e in read_log(log)][:2] == [1, 2]
    assert read_log(tmp_path / "none.jsonl") == []


def test_bad_schema_version_rejected():
    with pytest.raises(ValueError):
        Snapshot.loads('{"schema_version": 99}')
