"""P1.5 read adapter. Expected numbers come from the 2026-11-29 snapshot
(research §3); if the owner tags more tracks, refresh them deliberately."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from rkb_organizer.rb import adapter
from rkb_organizer.rb.key import resolve_key


def test_agent_registry_only_queried_by_explicit_id():
    for sql in adapter.ALL_READ_SQL:
        if "agentRegistry" in sql:
            assert re.search(r"registry_id\s*=\s*'[A-Za-z]+'", sql), sql
            assert "*" not in sql, sql


def test_every_mytag_read_filters_soft_deleted():
    for sql in (adapter.SQL_GROUPS, adapter.SQL_TAGS, adapter.SQL_LINKS):
        assert "rb_local_deleted" in sql


@pytest.fixture
def state(live_copy: Path):
    return adapter.read_state(live_copy, resolve_key(live_copy, keyfile=None))


def test_groups(state):
    assert sorted(g.name for g in state.groups.values()) == sorted(
        ["Genre", "Elements", "Situation", "pools"]
    )


def test_genre_group_tags(state):
    genre = state.group_by_name("Genre")
    assert genre is not None
    names = [t.name for t in state.tags_in_group(genre.id)]
    assert len(names) == 30
    assert {"[archived]", "[fx]", "skrillex", "tech house", "nEDM - kpop"} <= set(names)


def test_soft_deleted_tags_excluded(state):
    elements = state.group_by_name("Elements")
    names = {t.name for t in state.tags_in_group(elements.id)}
    assert "Piano" not in names and "Percussion" not in names
    assert {"long vocal", "chiptune"} <= names
    assert len(state.tags) == 48 - 4  # 48 live rows minus 4 groups


def test_links_and_tracks(state):
    assert state.link_total == 185
    assert len(state.links) == 158
    assert len(state.tracks) == 967
    tech_house = next(t for t in state.tags.values() if t.name == "tech house")
    assert state.link_count(tech_house.id) == 24
    assert all(cid in state.tracks for cid in state.links)


def test_local_update_count_read(state):
    assert state.local_update_count >= 134872


def _hashes(d: Path) -> dict[str, str]:
    return {
        f.name: hashlib.sha256(f.read_bytes()).hexdigest()
        for f in sorted(d.iterdir())
        if f.name.startswith("master.db")
    }


def test_read_live_state_never_touches_source_files(live_copy: Path):
    """read_live_state on a directory must leave every file byte-identical
    (no WAL checkpoint, no -shm rewrite) — this is how it treats the real library."""
    lib_dir = live_copy.parent
    before = _hashes(lib_dir)
    key = resolve_key(live_copy, keyfile=None)  # probe opens read-only
    before_after_probe = _hashes(lib_dir)
    state = adapter.read_live_state(lib_dir, key)
    after = _hashes(lib_dir)
    assert state.link_total == 185
    assert before == before_after_probe == after
    assert set(after) == {"master.db", "master.db-wal", "master.db-shm"}
