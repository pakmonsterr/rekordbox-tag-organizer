"""Snapshot + sync log (P3.4; R-SYNC-8, NFR-5, design §3.2/§7).

The snapshot is keyed by taxonomy ID (future.md hook) even though only
`genre` exists in v1:

    {"schema_version": 1,
     "taxonomies": {"genre": {
        "last_sync": "...",
        "nodes":  {"<key>": {"rb_tag_id": "...", "name": "...", "parents": [...]}},
        "tracks": {"<ContentID>": {"leaves": [...], "applied": [...], "path": "...",
                                   "comment": "<what the app appended to Comments>"}},
        "playlists": {"<path>": {"id": "<djmdPlaylist ID>", "kind": "folder|smart"}}}}}

`nodes` lets the planner tell app renames from rekordbox renames (OQ-07) and
find the tags of nodes deleted from the graph (OQ-05). `path` is the OQ-06
fallback for tracks whose ContentID changed.
Writes are atomic (temp file + fsync + rename).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .graph_io import atomic_write_text

SCHEMA_VERSION = 1
DEFAULT_TAXONOMY = "genre"


@dataclass(frozen=True)
class NodeEntry:
    rb_tag_id: str | None
    name: str
    parents: tuple[str, ...] = ()


@dataclass(frozen=True)
class TrackEntry:
    leaves: frozenset[str]
    applied: frozenset[str]
    path: str | None = None
    comment: str | None = None   # the genre list the app appended to Comments (R-SYNC-11)


@dataclass(frozen=True)
class PlaylistEntry:
    """A genre playlist or folder the app made (R-SYNC-12), by its path."""
    id: str | None
    kind: str        # "folder" | "smart"


@dataclass
class TaxonomySnapshot:
    last_sync: str | None = None
    nodes: dict[str, NodeEntry] = field(default_factory=dict)
    tracks: dict[str, TrackEntry] = field(default_factory=dict)
    playlists: dict[str, PlaylistEntry] = field(default_factory=dict)

    def to_json(self) -> dict:
        return {
            "last_sync": self.last_sync,
            "nodes": {k: {"rb_tag_id": n.rb_tag_id, "name": n.name, "parents": list(n.parents)}
                      for k, n in sorted(self.nodes.items())},
            "tracks": {t: {"leaves": sorted(e.leaves), "applied": sorted(e.applied), "path": e.path,
                           **({"comment": e.comment} if e.comment else {})}
                       for t, e in sorted(self.tracks.items())},
            **({"playlists": {p: {"id": e.id, "kind": e.kind}
                              for p, e in sorted(self.playlists.items()) if e.id}}
               if any(e.id for e in self.playlists.values()) else {}),
        }

    @classmethod
    def from_json(cls, d: dict) -> "TaxonomySnapshot":
        return cls(
            d.get("last_sync"),
            {k: NodeEntry(v.get("rb_tag_id"), v["name"], tuple(v.get("parents", ())))
             for k, v in d.get("nodes", {}).items()},
            {t: TrackEntry(frozenset(v.get("leaves", ())), frozenset(v.get("applied", ())),
                           v.get("path"), v.get("comment"))
             for t, v in d.get("tracks", {}).items()},
            {p: PlaylistEntry(v["id"], v["kind"]) for p, v in d.get("playlists", {}).items()},
        )


@dataclass
class Snapshot:
    taxonomies: dict[str, TaxonomySnapshot] = field(default_factory=dict)

    def get(self, taxonomy: str = DEFAULT_TAXONOMY) -> TaxonomySnapshot:
        return self.taxonomies.get(taxonomy) or TaxonomySnapshot()

    def put(self, snap: TaxonomySnapshot, taxonomy: str = DEFAULT_TAXONOMY) -> None:
        self.taxonomies[taxonomy] = snap

    def dumps(self) -> str:
        return json.dumps({"schema_version": SCHEMA_VERSION,
                           "taxonomies": {k: v.to_json() for k, v in sorted(self.taxonomies.items())}},
                          indent=1, ensure_ascii=False) + "\n"

    @classmethod
    def loads(cls, text: str) -> "Snapshot":
        d = json.loads(text)
        if d.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"unsupported snapshot schema_version {d.get('schema_version')!r}")
        return cls({k: TaxonomySnapshot.from_json(v) for k, v in d.get("taxonomies", {}).items()})

    @classmethod
    def load(cls, path: Path) -> "Snapshot":
        """Missing file = empty snapshot (first sync)."""
        if not path.is_file():
            return cls()
        return cls.loads(path.read_text(encoding="utf-8"))

    def save(self, path: Path) -> None:
        atomic_write_text(path, self.dumps())


# --- sync log (design §7) ----------------------------------------------------

def append_log(path: Path, entry: dict) -> None:
    """Append one JSON line and fsync. A torn last line is skipped by `read_log`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def read_log(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return out
