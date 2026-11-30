"""Library-level helpers that respect AGENTS.md rule 7 (live reads via temp copy)."""

from __future__ import annotations

from pathlib import Path

from .adapter import temp_copy
from .key import DEFAULT_KEYFILE, ResolvedKey, resolve_key


def resolve_library_key(
    library_dir: Path, config_key: str | None = None, keyfile: Path | None = DEFAULT_KEYFILE
) -> ResolvedKey:
    """Find a working key by probing a temp copy, never the live master.db."""
    with temp_copy(library_dir) as db:
        return resolve_key(db, config_key=config_key, keyfile=keyfile)
