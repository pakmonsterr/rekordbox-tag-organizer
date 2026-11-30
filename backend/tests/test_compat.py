"""P2.6 compatibility check."""

from __future__ import annotations

import plistlib
from dataclasses import replace
from pathlib import Path

import pytest

from rkb_organizer.rb.writer import LibraryWriter
from rkb_organizer.safety import compat

from .dbutil import KEY


@pytest.fixture
def apps(tmp_path: Path) -> dict[str, Path]:
    """Fake app bundles so tests don't depend on what's installed."""
    out = {}
    for name, ver in (("rekordbox6", "6.8.8.0308"), ("rekordbox7", "7.2.14.0323")):
        app = tmp_path / "Applications" / f"{name}.app"
        (app / "Contents").mkdir(parents=True)
        with (app / "Contents" / "Info.plist").open("wb") as f:
            plistlib.dump({"CFBundleShortVersionString": ver}, f)
        out[name] = app
    return out


def _bump(apps: dict[str, Path], name: str, ver: str) -> None:
    with (apps[name] / "Contents" / "Info.plist").open("wb") as f:
        plistlib.dump({"CFBundleShortVersionString": ver}, f)


def test_fingerprint_contents(live_copy: Path, apps):
    fp = compat.take_fingerprint(live_copy.parent, apps)
    assert fp.app_versions == {"rekordbox6": "6.8.8.0308", "rekordbox7": "7.2.14.0323"}
    assert fp.decrypt_ok and fp.key_source == "universal"
    assert len(fp.schema_hash) == 64
    names = {r[1] for r in fp.full_schema}
    assert {"djmdMyTag", "djmdSongMyTag", "djmdContent", "agentRegistry"} <= names
    # no table *contents* in the fingerprint (agentRegistry holds credentials)
    assert "agentCredentials" not in repr(fp)


def test_no_baseline_is_read_only(live_copy: Path, tmp_path: Path, apps):
    st = compat.check(live_copy.parent, tmp_path / "baseline.json", apps)
    assert not st.writable and st.reason == "no approved baseline yet"


def test_approved_baseline_is_writable(live_copy: Path, tmp_path: Path, apps):
    bl = tmp_path / "baseline.json"
    compat.approve(compat.take_fingerprint(live_copy.parent, apps), bl)
    st = compat.check(live_copy.parent, bl, apps)
    assert st.writable and st.reason == "ok"


def test_data_changes_do_not_trip_the_check(live_copy: Path, tmp_path: Path, apps):
    bl = tmp_path / "baseline.json"
    compat.approve(compat.take_fingerprint(live_copy.parent, apps), bl)
    with LibraryWriter.session(live_copy, KEY) as w:
        w.create_group("ZZ data only")
    assert compat.check(live_copy.parent, bl, apps).writable


def test_version_bump_goes_read_only_with_readable_diff(live_copy: Path, tmp_path: Path, apps):
    bl = tmp_path / "baseline.json"
    compat.approve(compat.take_fingerprint(live_copy.parent, apps), bl)
    _bump(apps, "rekordbox6", "6.8.9.0001")
    st = compat.check(live_copy.parent, bl, apps)
    assert not st.writable
    assert st.differences == ["rekordbox6: 6.8.8.0308 -> 6.8.9.0001"]


def test_schema_change_detected(live_copy: Path, tmp_path: Path, apps):
    bl = tmp_path / "baseline.json"
    compat.approve(compat.take_fingerprint(live_copy.parent, apps), bl)
    from rkb_organizer.rb.adapter import connect

    conn = connect(live_copy, KEY, read_only=False)
    conn.execute("ALTER TABLE djmdMyTag ADD COLUMN NewThing INTEGER")
    conn.commit()
    conn.close()
    st = compat.check(live_copy.parent, bl, apps)
    assert not st.writable
    assert any("schema changed" in d and "djmdMyTag" in d for d in st.differences)


def test_undecryptable_library(live_copy: Path, tmp_path: Path, apps, monkeypatch):
    bl = tmp_path / "baseline.json"
    compat.approve(compat.take_fingerprint(live_copy.parent, apps), bl)
    from rkb_organizer.rb import key as keymod

    monkeypatch.setattr(keymod, "universal_key", lambda: "c" * 64)
    st = compat.check(live_copy.parent, bl, apps)
    assert not st.writable and st.reason == "library cannot be decrypted"
    with pytest.raises(ValueError):
        compat.approve(st.fingerprint, bl)


def test_uninstalled_app_reported(live_copy: Path, tmp_path: Path, apps):
    bl = tmp_path / "baseline.json"
    compat.approve(compat.take_fingerprint(live_copy.parent, apps), bl)
    gone = dict(apps, rekordbox7=tmp_path / "nope.app")
    st = compat.check(live_copy.parent, bl, gone)
    assert st.differences == ["rekordbox7: 7.2.14.0323 -> not installed"]
