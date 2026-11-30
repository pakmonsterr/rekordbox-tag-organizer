"""Database key resolution (R-SAFE-7, design §11).

Order: explicit config key -> ~/.rekordbox_key -> pyrekordbox's built-in
universal key. The first candidate that decrypts the library wins.

The universal key is the community-known rekordbox 6/7 SQLCipher key. We take
it from pyrekordbox (which ships it obfuscated and decodes it locally) instead
of embedding it here. The same key is used by djpitnick/rekordbox-relocator
(MIT), whose `~/.rekordbox_key` override convention we also follow.

The key value is never logged, printed or put in an exception message. Only
its *source* is reported.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import sqlcipher3

KeySource = Literal["config", "keyfile", "universal"]

DEFAULT_KEYFILE = Path.home() / ".rekordbox_key"
_KEY_RE = re.compile(r"^[0-9a-f]{64}$")

# pyrekordbox logs the key at DEBUG level when it opens a database.
logging.getLogger("pyrekordbox").setLevel(logging.INFO)


class KeyResolutionError(RuntimeError):
    """No candidate key could decrypt the library."""


@dataclass(frozen=True)
class ResolvedKey:
    source: KeySource
    value: str = field(repr=False)

    def __str__(self) -> str:  # never expose the value by accident
        return f"<key from {self.source}>"


def is_valid_key_format(key: str) -> bool:
    return bool(_KEY_RE.match(key))


def universal_key() -> str:
    from pyrekordbox.masterdb.database import BLOB
    from pyrekordbox.utils import deobfuscate

    return deobfuscate(BLOB)


def candidate_keys(
    config_key: str | None = None,
    keyfile: Path | None = DEFAULT_KEYFILE,
) -> list[ResolvedKey]:
    """Candidates in priority order. Malformed keys are skipped (not errors)."""
    out: list[ResolvedKey] = []
    if config_key and is_valid_key_format(config_key.strip()):
        out.append(ResolvedKey("config", config_key.strip()))
    if keyfile is not None and keyfile.is_file():
        text = keyfile.read_text().strip()
        if is_valid_key_format(text):
            out.append(ResolvedKey("keyfile", text))
    out.append(ResolvedKey("universal", universal_key()))
    return out


def probe_key(db_path: Path, key: str) -> int | None:
    """Return the track count if `key` decrypts `db_path`, else None.

    Opens read-only. Only used on fixture copies or temporary read copies;
    callers must not point this at the live library while rekordbox runs.
    """
    if not is_valid_key_format(key):  # also guards the PRAGMA interpolation
        return None
    conn = sqlcipher3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        conn.execute(f"PRAGMA key = '{key}'")
        (count,) = conn.execute("SELECT count(*) FROM djmdContent").fetchone()
        return int(count)
    except sqlcipher3.DatabaseError:
        return None
    finally:
        conn.close()


def resolve_key(
    db_path: Path,
    config_key: str | None = None,
    keyfile: Path | None = DEFAULT_KEYFILE,
) -> ResolvedKey:
    for cand in candidate_keys(config_key, keyfile):
        if probe_key(db_path, cand.value) is not None:
            return cand
    raise KeyResolutionError(
        "No key decrypts the rekordbox library (tried: "
        + ", ".join(c.source for c in candidate_keys(config_key, keyfile))
        + "). The app stays read-only; see open-questions OQ-18."
    )
