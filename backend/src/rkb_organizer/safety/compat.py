"""Compatibility check (R-SAFE-2/3, design §5; answers the owner's
"can we detect a rekordbox update?" question, research §4).

Fingerprint = installed rekordbox versions (Info.plist) + pyrekordbox version
+ whether a key decrypts the library (and which source) + a hash of the
schema of the tables we touch. Any difference from the owner-approved
baseline puts the app in read-only mode until it is re-approved.
Reads go through a temp copy (AGENTS.md rule 7).
"""

from __future__ import annotations

import hashlib
import json
import plistlib
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..rb.adapter import connect, temp_copy
from ..rb.key import KeyResolutionError
from ..rb.library import resolve_library_key

APPS = {
    "rekordbox6": Path("/Applications/rekordbox 6/rekordbox.app"),
    "rekordbox7": Path("/Applications/rekordbox 7/rekordbox.app"),
}
TOUCHED_TABLES = ("djmdMyTag", "djmdSongMyTag", "djmdContent", "agentRegistry", "djmdPlaylist")


@dataclass
class Fingerprint:
    app_versions: dict[str, str | None]
    pyrekordbox_version: str
    decrypt_ok: bool
    key_source: str | None
    schema_hash: str | None
    full_schema: list[list[str]] = field(default_factory=list)
    taken_at: str = ""

    def comparable(self) -> dict:
        d = asdict(self)
        d.pop("full_schema")
        d.pop("taken_at")
        return d


@dataclass
class CompatStatus:
    fingerprint: Fingerprint
    baseline: Fingerprint | None
    differences: list[str]

    @property
    def writable(self) -> bool:
        return self.baseline is not None and not self.differences and self.fingerprint.decrypt_ok

    @property
    def reason(self) -> str:
        if not self.fingerprint.decrypt_ok:
            return "library cannot be decrypted"
        if self.baseline is None:
            return "no approved baseline yet"
        if self.differences:
            return "changed since approval: " + "; ".join(self.differences)
        return "ok"


def app_version(app: Path) -> str | None:
    plist = app / "Contents" / "Info.plist"
    if not plist.is_file():
        return None
    with plist.open("rb") as f:
        return plistlib.load(f).get("CFBundleShortVersionString")


def _normalize(sql: str | None) -> str:
    return re.sub(r"\s+", " ", sql or "").strip()


def schema_of(db: Path, key) -> tuple[str, list[list[str]]]:
    conn = connect(db, key, read_only=True)
    try:
        allrows = conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()
    finally:
        conn.close()
    touched = [
        f"{t}|{n}|{_normalize(s)}" for t, n, tbl, s in allrows if tbl in TOUCHED_TABLES
    ]
    digest = hashlib.sha256("\n".join(touched).encode()).hexdigest()
    full = [[t, n, tbl, _normalize(s)] for t, n, tbl, s in allrows]
    return digest, full


def take_fingerprint(library_dir: Path, apps: dict[str, Path] = APPS) -> Fingerprint:
    import pyrekordbox

    versions = {name: app_version(path) for name, path in apps.items()}
    try:
        key = resolve_library_key(library_dir)
    except KeyResolutionError:
        return Fingerprint(versions, pyrekordbox.__version__, False, None, None,
                           taken_at=datetime.now(timezone.utc).isoformat())
    with temp_copy(library_dir) as db:
        digest, full = schema_of(db, key)
    return Fingerprint(versions, pyrekordbox.__version__, True, key.source, digest, full,
                       datetime.now(timezone.utc).isoformat())


def diff(current: Fingerprint, baseline: Fingerprint) -> list[str]:
    out: list[str] = []
    for app in sorted(set(current.app_versions) | set(baseline.app_versions)):
        a, b = baseline.app_versions.get(app), current.app_versions.get(app)
        if a != b:
            out.append(f"{app}: {a or 'not installed'} -> {b or 'not installed'}")
    if current.pyrekordbox_version != baseline.pyrekordbox_version:
        out.append(f"pyrekordbox: {baseline.pyrekordbox_version} -> {current.pyrekordbox_version}")
    if current.decrypt_ok != baseline.decrypt_ok:
        out.append("decryption " + ("now works" if current.decrypt_ok else "FAILS"))
    if current.key_source != baseline.key_source:
        out.append(f"key source: {baseline.key_source} -> {current.key_source}")
    if current.schema_hash != baseline.schema_hash:
        before = {tuple(r[:2]): r[3] for r in baseline.full_schema}
        after = {tuple(r[:2]): r[3] for r in current.full_schema}
        changed = sorted(
            f"{t} {n}"
            for (t, n) in set(before) | set(after)
            if before.get((t, n)) != after.get((t, n))
        )
        out.append("schema changed: " + (", ".join(changed[:10]) or "touched tables"))
    return out


def load_baseline(path: Path) -> Fingerprint | None:
    if not path.is_file():
        return None
    return Fingerprint(**json.loads(path.read_text()))


def approve(fp: Fingerprint, path: Path) -> None:
    if not fp.decrypt_ok:
        raise ValueError("cannot approve a fingerprint whose library does not decrypt")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(fp), indent=2))
    tmp.replace(path)


def check(library_dir: Path, baseline_path: Path, apps: dict[str, Path] = APPS) -> CompatStatus:
    fp = take_fingerprint(library_dir, apps)
    base = load_baseline(baseline_path)
    return CompatStatus(fp, base, diff(fp, base) if base else [])
