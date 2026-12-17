"""Execute a Plan through a writer (real `LibraryWriter` or `FakeWriter`).

Order: groups → tags (create, rename, move, reorder) → deleted tags →
link removals → link adds → group deletes → track comments → genre playlists
(create, parents first → change → delete, deepest first). The caller runs this inside one
writer session/transaction (R-SYNC-7) and only then saves the graph and the
snapshot it returns.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol

from .graph import Graph
from .planner import Plan
from .snapshot import NodeEntry, PlaylistEntry, TaxonomySnapshot


class TagWriter(Protocol):
    def create_group(self, name: str, seq: int | None = None) -> str: ...
    def create_tag(self, name: str, group_id: str, seq: int | None = None) -> str: ...
    def rename(self, row_id: str, name: str) -> None: ...
    def set_seq(self, row_id: str, seq: int | None) -> None: ...
    def move_tag(self, tag_id: str, group_id: str, seq: int | None = None) -> None: ...
    def delete_tag(self, tag_id: str) -> None: ...
    def delete_group(self, group_id: str) -> None: ...
    def add_link(self, content_id: str, tag_id: str) -> str | None: ...
    def remove_link(self, content_id: str, tag_id: str) -> int: ...
    def set_comment(self, content_id: str, old: str, new: str) -> None: ...
    def create_playlist(self, name: str, parent_id: str, seq: int, conditions=None) -> str: ...
    def update_playlist(self, playlist_id: str, *, name=None, parent_id=None, seq=None,
                        conditions=None) -> None: ...
    def delete_playlist(self, playlist_id: str) -> None: ...


class PlanBlocked(RuntimeError):
    pass


def apply_plan(plan: Plan, writer: TagWriter, graph: Graph,
               playlist_ids: dict[str, str] | None = None) -> Graph:
    """Apply `plan`; return the updated graph (new IDs, groups, names). `graph` is untouched.
    `playlist_ids`, if given, receives path -> row ID of every genre playlist."""
    if plan.blocked:
        raise PlanBlocked(f"{len(plan.conflicts)} unresolved conflict(s)")
    g = graph.copy()
    for key, name in plan.graph_renames.items():
        g.rename(key, name)

    for op in plan.create_groups:
        g.managed_groups[op.level] = writer.create_group(op.name, op.seq)
    for op in plan.create_tags:
        tid = writer.create_tag(op.name, g.managed_groups[op.level], op.seq)
        g.set_rb_tag_id(op.node, tid)
    for op in plan.renames:
        writer.rename(op.tag_id, op.new)
    for op in plan.moves:
        writer.move_tag(op.tag_id, g.managed_groups[op.level], op.seq)
    for op in plan.reorders:
        writer.set_seq(op.tag_id, op.seq)
    for op in plan.delete_tags:
        writer.delete_tag(op.tag_id)
    for op in plan.link_removes:
        writer.remove_link(op.track, op.tag_id)
    for op in plan.link_adds:
        writer.add_link(op.track, g.nodes[op.node].rb_tag_id)
    for op in plan.delete_groups:
        writer.delete_group(op.group_id)
    for op in plan.comments:
        writer.set_comment(op.track, op.old, op.new)

    ids = {p: e.id for p, e in plan.playlists.items() if e.id}

    def ref(r: str) -> str:
        return r[1:] if r.startswith("@") else ids[r]

    for op in sorted(plan.create_playlists, key=lambda o: o.path.count("/")):
        ids[op.path] = writer.create_playlist(op.name, ref(op.parent), op.seq, op.conditions)
    for op in plan.update_playlists:
        writer.update_playlist(op.playlist_id, name=op.name,
                               parent_id=ref(op.parent) if op.parent else None,
                               seq=op.seq, conditions=op.conditions)
    for op in sorted(plan.delete_playlists, key=lambda o: -o.path.count("/")):
        writer.delete_playlist(op.playlist_id)
    if playlist_ids is not None:
        playlist_ids.update({p: i for p, i in ids.items() if p in plan.playlists})
    return g


def next_snapshot(plan: Plan, applied_graph: Graph, now: datetime | None = None,
                  playlist_ids: dict[str, str] | None = None) -> TaxonomySnapshot:
    ids = playlist_ids or {}
    return TaxonomySnapshot(
        last_sync=(now or datetime.now(timezone.utc)).isoformat(),
        nodes={k: NodeEntry(n.rb_tag_id, n.name, n.parents) for k, n in applied_graph.nodes.items()},
        tracks=dict(plan.tracks),
        playlists={p: PlaylistEntry(e.id or ids.get(p), e.kind) for p, e in plan.playlists.items()
                   if e.id or p in ids},
    )
