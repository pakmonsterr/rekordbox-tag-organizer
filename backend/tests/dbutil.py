"""Test helpers for inspecting library copies."""

from __future__ import annotations

import hashlib
from pathlib import Path

from rkb_organizer.rb.adapter import connect
from rkb_organizer.rb.key import ResolvedKey, universal_key

KEY = ResolvedKey("universal", universal_key())


def rows(db: Path, sql: str, params: tuple = ()) -> list[tuple]:
    conn = connect(db, KEY, read_only=True)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def one(db: Path, sql: str, params: tuple = ()):
    r = rows(db, sql, params)
    return r[0] if r else None


def table_hash(db: Path, table: str, exclude_ids: set[str] = frozenset()) -> str:
    """Hash every row of `table` (ordered by ID), skipping `exclude_ids`."""
    h = hashlib.sha256()
    for row in rows(db, f"SELECT * FROM {table} ORDER BY ID"):
        if str(row[0]) in exclude_ids:
            continue
        h.update(repr(row).encode())
    return h.hexdigest()


def usn(db: Path) -> int:
    return one(db, "SELECT int_1 FROM agentRegistry WHERE registry_id = 'localUpdateCount'")[0]


def other_tables_hash(db: Path) -> str:
    """Hash of every table except the My Tag tables and agentRegistry."""
    names = [
        n
        for (n,) in rows(db, "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
        if n not in ("djmdMyTag", "djmdSongMyTag", "agentRegistry")
    ]
    h = hashlib.sha256()
    for n in names:
        for row in rows(db, f"SELECT * FROM `{n}`"):
            h.update(repr(row).encode())
    return h.hexdigest()
