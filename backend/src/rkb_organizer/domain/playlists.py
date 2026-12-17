"""Genre playlists (R-SYNC-12): one intelligent playlist per genre, in folders
that follow the genre tree.

Layout (owner decision 2026-12-16). Each top genre (no parents; "EDM",
"Non-EDM") goes into a playlist folder the owner picks, usually one of their
own. A folder the owner doesn't pick is made by the app at the top level.
Inside it:

    All EDM              intelligent playlist for the top genre itself
    Bass/                a genre with subgenres becomes a folder ...
      All Bass           ... holding an "All" playlist for the genre
      Dubstep/ ...       ... and its subgenres, recursively
      Melodic Bass       a genre without subgenres is one intelligent playlist

A genre with several parents appears under each of them (duplicates are
intended). Every rule is "Comments contains #Token" (R-SYNC-11 writes the
tokens), plus "does not contain" for longer tokens that start with this one
but aren't its subgenres (#Electro vs #ElectroPop, research §10).

Ownership: the app only touches djmdPlaylist rows it created, remembered in
the snapshot by *path* ("edm/bass/dubstep", "edm/*" for an "All" playlist).
The owner's own playlists in the same folders are never changed; the app's
items are ordered after them. If the owner renames or edits one of the app's
playlists in rekordbox, the next sync puts it back.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..rb.models import (OP_CONTAINS, OP_NOT_CONTAINS, PL_FOLDER, PL_SMART, ROOT_PARENT, Conditions,
                         LibraryState, pl_owner_key, smart_list_xml)
from .comments import genre_token
from .graph import Graph, norm_name
from .snapshot import PlaylistEntry

ALL = "*"


# --- ops ---------------------------------------------------------------------

@dataclass(frozen=True)
class CreatePlaylist:
    path: str
    name: str
    parent: str              # an app path, or "@<row ID>" / "@root"
    seq: int
    conditions: Conditions | None   # None = folder
    where: str               # for the preview: "EDM › Bass"


@dataclass(frozen=True)
class UpdatePlaylist:
    path: str
    playlist_id: str
    where: str
    old_name: str
    name: str | None = None
    parent: str | None = None
    seq: int | None = None
    conditions: Conditions | None = None


@dataclass(frozen=True)
class DeletePlaylist:
    path: str
    playlist_id: str
    name: str
    folder: bool


@dataclass
class PlaylistPlan:
    creates: list[CreatePlaylist] = field(default_factory=list)
    updates: list[UpdatePlaylist] = field(default_factory=list)
    deletes: list[DeletePlaylist] = field(default_factory=list)
    entries: dict[str, PlaylistEntry] = field(default_factory=dict)   # next snapshot
    owned: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Want:
    path: str
    name: str
    parent: str              # app path or "@<id>"
    container: str           # the parent as a key for ordering (same as parent)
    conditions: Conditions | None
    where: str
    order: tuple


# --- rules -------------------------------------------------------------------

def conditions_for(graph: Graph, key: str) -> Conditions:
    tok = genre_token(graph.nodes[key].name)
    out: list[tuple[int, str]] = [(OP_CONTAINS, tok)]
    seen = {tok.casefold()}
    for other in sorted(graph.nodes.values(), key=lambda n: genre_token(n.name)):
        t = genre_token(other.name)
        if t.casefold() in seen or not t.casefold().startswith(tok.casefold()):
            continue
        if key in graph.ancestors(other.key):
            continue                 # a subgenre: its tracks carry this genre anyway
        seen.add(t.casefold())
        out.append((OP_NOT_CONTAINS, t))
    return tuple(out)


# --- desired layout -------------------------------------------------------------

def _desired(graph: Graph, state: LibraryState, folders: Mapping[str, str], ours: set[str],
             warnings: list[str]) -> list[_Want]:
    want: list[_Want] = []
    conds = {k: conditions_for(graph, k) for k in graph.nodes}

    def walk(key: str, path: str, parent: str, where: str) -> None:
        n = graph.nodes[key]
        kids = sorted(graph.children(key), key=lambda c: (norm_name(graph.nodes[c].name), c))
        order = (1, norm_name(n.name), key)
        if not kids:
            want.append(_Want(path, n.name, parent, parent, conds[key], where, order))
            return
        want.append(_Want(path, n.name, parent, parent, None, where, order))
        inner = f"{where} › {n.name}"
        want.append(_Want(f"{path}/{ALL}", f"All {n.name}", path, path, conds[key], inner, (0,)))
        for c in kids:
            walk(c, f"{path}/{c}", path, inner)

    roots = sorted((n for n in graph.nodes.values() if not n.parents),
                   key=lambda n: (norm_name(n.name), n.key))
    top_seq = max((p.seq or 0 for p in state.playlists.values()
                   if p.parent_id == ROOT_PARENT and p.id not in ours), default=0)
    for r in roots:
        fid = folders.get(r.key)
        if fid:
            row = state.playlists.get(fid)
            if row is None or row.attribute != PL_FOLDER:
                warnings.append(f"the playlist folder chosen for '{r.name}' is gone; "
                                "its genre playlists were left out")
                continue
            container, where = f"@{fid}", row.name
        else:
            top_seq += 1
            want.append(_Want(r.key, r.name, "@" + ROOT_PARENT, "@" + ROOT_PARENT, None, "",
                              (top_seq,)))
            container, where = r.key, r.name
        want.append(_Want(f"{r.key}/{ALL}", f"All {r.name}",
                          container, container, conds[r.key], where, (0,)))
        kids = sorted(graph.children(r.key), key=lambda c: (norm_name(graph.nodes[c].name), c))
        for c in kids:
            walk(c, f"{r.key}/{c}", container, where)
    return want


# --- plan ----------------------------------------------------------------------

def plan_playlists(graph: Graph, state: LibraryState, snap: Mapping[str, PlaylistEntry], *,
                   enabled: bool, folders: Mapping[str, str] | None = None) -> PlaylistPlan:
    out = PlaylistPlan()
    live: dict[str, str] = {}               # path -> live row ID of ours
    for path, e in snap.items():
        if e.id in state.playlists:
            live[path] = e.id
            out.owned.add(pl_owner_key(e.id))
    ours = set(live.values())

    want = _desired(graph, state, folders or {}, ours, out.warnings) if enabled else []
    wanted = {w.path for w in want}

    # sequence numbers: the owner's items in a folder first, then ours in order
    def row_of(ref: str) -> str | None:
        if ref.startswith("@"):
            return ref[1:]
        return live.get(ref)

    def base(container: str) -> int:
        rid = row_of(container)
        if rid is None:
            return 0                          # a folder made in this sync: only ours inside
        return max((p.seq or 0 for p in state.playlists.values()
                    if p.parent_id == rid and p.id not in ours), default=0)

    by_container: dict[str, list[_Want]] = {}
    for w in want:
        by_container.setdefault(w.container, []).append(w)
    seq: dict[str, int] = {}
    for c, ws in by_container.items():
        if c == "@" + ROOT_PARENT:
            for w in ws:
                seq[w.path] = w.order[0]      # appended after the owner's top-level items
            continue
        for i, w in enumerate(sorted(ws, key=lambda w: w.order), start=1):
            seq[w.path] = base(c) + i

    for w in want:
        rid = live.get(w.path)
        kind = PL_FOLDER if w.conditions is None else PL_SMART
        row = state.playlists.get(rid) if rid else None
        if row is not None and row.attribute != kind:
            out.deletes.append(DeletePlaylist(w.path, row.id, row.name, row.attribute == PL_FOLDER))
            row = None
        if row is None:
            if w.path in snap and snap[w.path].id not in state.playlists:
                out.warnings.append(f"genre playlist '{w.name}' was deleted in rekordbox; "
                                    "it will be made again")
            out.creates.append(CreatePlaylist(w.path, w.name, w.parent, seq[w.path], w.conditions,
                                              w.where))
            out.entries[w.path] = PlaylistEntry(None, "folder" if kind == PL_FOLDER else "smart")
            continue
        out.entries[w.path] = PlaylistEntry(row.id, "folder" if kind == PL_FOLDER else "smart")
        parent_id = row_of(w.parent)
        changes: dict = {}
        if row.name != w.name:
            changes["name"] = w.name
        if parent_id != row.parent_id:
            changes["parent"] = w.parent if parent_id is None else f"@{parent_id}"
        if row.seq != seq[w.path]:
            changes["seq"] = seq[w.path]
        if w.conditions is not None and row.smart_list != smart_list_xml(row.id, w.conditions):
            changes["conditions"] = w.conditions
        if changes:
            out.updates.append(UpdatePlaylist(w.path, row.id, w.where, row.name, **changes))

    # ours, no longer wanted: deepest first; keep a folder the owner put things in
    moving = {live[w.path] for w in want if w.path in live}     # kept, maybe moved elsewhere
    kept: set[str] = set()
    for path in sorted((p for p in live if p not in wanted), key=lambda p: -p.count("/")):
        rid = live[path]
        row = state.playlists[rid]
        inside = [p for p in state.playlists.values() if p.parent_id == rid
                  and (p.id not in ours or p.id in kept) and p.id not in moving]
        if inside:
            out.warnings.append(f"genre folder '{row.name}' holds playlists of yours, so it was kept")
            out.entries[path] = snap[path]
            kept.add(rid)
            continue
        out.deletes.append(DeletePlaylist(path, rid, row.name, row.attribute == PL_FOLDER))
    return out
