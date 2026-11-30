from __future__ import annotations

from pathlib import Path

import pytest

from rkb_organizer.rb import key as keymod
from rkb_organizer.rb.key import (
    KeyResolutionError,
    ResolvedKey,
    candidate_keys,
    is_valid_key_format,
    probe_key,
    resolve_key,
)

FAKE = "a" * 64
FAKE2 = "b" * 64


def test_format_validation():
    assert is_valid_key_format(FAKE)
    assert not is_valid_key_format("A" * 64)  # uppercase rejected
    assert not is_valid_key_format("a" * 63)
    assert not is_valid_key_format("x'; DROP TABLE djmdContent; --")


def test_universal_key_has_valid_format():
    assert is_valid_key_format(keymod.universal_key())


def test_precedence_config_then_keyfile_then_universal(tmp_path: Path):
    kf = tmp_path / ".rekordbox_key"
    kf.write_text(FAKE2 + "\n")
    sources = [c.source for c in candidate_keys(config_key=FAKE, keyfile=kf)]
    assert sources == ["config", "keyfile", "universal"]


def test_missing_or_malformed_sources_are_skipped(tmp_path: Path):
    kf = tmp_path / ".rekordbox_key"
    kf.write_text("not-a-key")
    sources = [c.source for c in candidate_keys(config_key="short", keyfile=kf)]
    assert sources == ["universal"]
    sources = [c.source for c in candidate_keys(keyfile=tmp_path / "absent")]
    assert sources == ["universal"]


def test_key_value_never_in_repr_or_str():
    rk = ResolvedKey("config", FAKE)
    assert FAKE not in repr(rk)
    assert FAKE not in str(rk)


def test_probe_rejects_malformed_key_without_opening(tmp_path: Path):
    assert probe_key(tmp_path / "nope.db", "bad") is None


# --- integration (needs a library snapshot) ---------------------------------


def test_universal_key_decrypts_live_copy(live_copy: Path):
    rk = resolve_key(live_copy, keyfile=None)
    assert rk.source == "universal"
    assert probe_key(live_copy, rk.value) > 0


def test_wrong_config_key_falls_through_to_universal(live_copy: Path):
    rk = resolve_key(live_copy, config_key=FAKE, keyfile=None)
    assert rk.source == "universal"


def test_no_working_key_raises_without_leaking(live_copy: Path, monkeypatch):
    monkeypatch.setattr(keymod, "universal_key", lambda: FAKE2)
    with pytest.raises(KeyResolutionError) as exc:
        resolve_key(live_copy, config_key=FAKE, keyfile=None)
    assert FAKE not in str(exc.value) and FAKE2 not in str(exc.value)
