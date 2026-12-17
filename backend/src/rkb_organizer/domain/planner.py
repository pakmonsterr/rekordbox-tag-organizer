"""Sync planner (P3.3; design §4, R-SYNC-3..6, 9, R-IMP-5, OQ-05/06/07/13).

`compute_plan(graph, state, snapshot)` is a pure function. It never touches
the database; `apply.apply_plan` executes a plan through a writer.

Ownership (design §3.3): a tag is ours iff it is some node's `rb_tag_id`, or it
belongs to a node that was deleted from the graph since the last sync (found
via the snapshot). A group is ours iff it is in `managed_groups`. Every other
row is foreign and never appears in a plan, except the import source group
when the owner opts in to deleting it (R-IMP-5).

Ops refer to graph nodes by key; IDs of rows created during the same sync are
resolved at apply time.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from ..rb.models import LibraryState
from .comments import genre_list, plan_comment
from .graph import Graph, norm_name
from .playlists import CreatePlaylist, DeletePlaylist, UpdatePlaylist, plan_playlists
from .snapshot import PlaylistEntry, TaxonomySnapshot, TrackEntry

NameChoice = Literal["app", "rekordbox"]
DeleteChoice = Literal["reassign", "remove"]


# --- ops ---------------------------------------------------------------------

@dataclass(frozen=True)
class CreateGroup:
    level: int
    name: str
    seq: int | None


@dataclass(frozen=True)
class CreateTag:
    node: str
    name: str
    level: int
    seq: int


@dataclass(frozen=True)
class RenameTag:
    node: str
    tag_id: str
    old: str
    new: str


@dataclass(frozen=True)
class MoveTag:
    node: str
    tag_id: str
    from_group: str
    level: int
    seq: int


@dataclass(frozen=True)
class SetSeq:
    node: str
    tag_id: str
    seq: int


@dataclass(frozen=True)
class DeleteTag:
    node: str
    tag_id: str
    name: str


@dataclass(frozen=True)
class DeleteGroup:
    group_id: str
    name: str


@dataclass(frozen=True)
class AddLink:
    track: str
    node: str


@dataclass(frozen=True)
class RemoveLink:
    track: str
    node: str
    tag_id: str


@dataclass(frozen=True)
class SetComment:
    """R-SYNC-11: rewrite the genre list at the end of a track's Comments."""
    track: str
    old: str
    new: str


# --- findings ----------------------------------------------------------------

@dataclass(frozen=True)
class NameConflict:
    """OQ-07: the tag was renamed in rekordbox (or in both places). Owner picks."""
    node: str
    app_name: str
    rb_name: str


@dataclass(frozen=True)
class DeletedLeafConflict:
    """OQ-05: a node deleted from the graph is still a leaf on tracks. Owner picks."""
    node: str
    name: str
    tracks: int


@dataclass(frozen=True)
class UnknownTag:
    """R-SYNC-9: a tag inside a managed group that isn't in the graph."""
    tag_id: str
    name: str
    level: int
    tracks: int


@dataclass(frozen=True)
class ImpliedReAdd:
    """R-SYNC-5: the owner removed an ancestor in rekordbox, but a leaf implies it."""
    track: str
    node: str
    implied_by: tuple[str, ...]


@dataclass
class Plan:
    create_groups: list[CreateGroup] = field(default_factory=list)
    create_tags: list[CreateTag] = field(default_factory=list)
    renames: list[RenameTag] = field(default_factory=list)
    moves: list[MoveTag] = field(default_factory=list)
    reorders: list[SetSeq] = field(default_factory=list)
    delete_tags: list[DeleteTag] = field(default_factory=list)
    link_removes: list[RemoveLink] = field(default_factory=list)
    link_adds: list[AddLink] = field(default_factory=list)
    delete_groups: list[DeleteGroup] = field(default_factory=list)
    comments: list[SetComment] = field(default_factory=list)
    create_playlists: list[CreatePlaylist] = field(default_factory=list)
    update_playlists: list[UpdatePlaylist] = field(default_factory=list)
    delete_playlists: list[DeletePlaylist] = field(default_factory=list)

    graph_renames: dict[str, str] = field(default_factory=dict)  # node -> name (rekordbox won)
    conflicts: list[NameConflict | DeletedLeafConflict] = field(default_factory=list)
    unknown_tags: list[UnknownTag] = field(default_factory=list)
    implied_readds: list[ImpliedReAdd] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    offer_delete_group: DeleteGroup | None = None

    owned_ids: frozenset[str] = frozenset()       # rows the writer may touch
    tracks: dict[str, TrackEntry] = field(default_factory=dict)  # next snapshot's tracks
    playlists: dict[str, PlaylistEntry] = field(default_factory=dict)  # next snapshot's playlists

    @property
    def blocked(self) -> bool:
        return bool(self.conflicts)

    def db_ops(self) -> list:
        return [*self.create_groups, *self.create_tags, *self.renames, *self.moves,
                *self.reorders, *self.delete_tags, *self.link_removes, *self.link_adds,
                *self.delete_groups, *self.comments, *self.create_playlists,
                *self.update_playlists, *self.delete_playlists]

    @property
    def is_noop(self) -> bool:
        return not self.db_ops() and not self.graph_renames

    def summary(self) -> dict[str, int]:
        return {
            "groups_created": len(self.create_groups),
            "tags_created": len(self.create_tags),
            "tags_renamed": len(self.renames),
            "tags_moved": len(self.moves),
            "tags_reordered": len(self.reorders),
            "tags_deleted": len(self.delete_tags),
            "links_added": len(self.link_adds),
            "links_removed": len(self.link_removes),
            "groups_deleted": len(self.delete_groups),
            "comments_changed": len(self.comments),
            "playlists_created": len(self.create_playlists),
            "playlists_changed": len(self.update_playlists),
            "playlists_deleted": len(self.delete_playlists),
        }


# --- planner -----------------------------------------------------------------

def compute_plan(
    graph: Graph,
    state: LibraryState,
    snap: TaxonomySnapshot,
    *,
    name_choices: Mapping[str, NameChoice] | None = None,
    delete_choices: Mapping[str, DeleteChoice] | None = None,
    source_group_id: str | None = None,
    delete_source_group: bool = False,
    genre_comments: bool = False,
    genre_playlists: bool = False,
    playlist_folders: Mapping[str, str] | None = None,
) -> Plan:
    graph.validate()
    name_choices = name_choices or {}
    delete_choices = delete_choices or {}
    plan = Plan()
    owned: set[str] = set()

    # -- which rekordbox rows are ours ------------------------------------
    tag_of: dict[str, str] = {}             # node -> live tag id
    node_of_tag: dict[str, str] = {}        # live tag id -> node
    for n in graph.nodes.values():
        if n.rb_tag_id:
            owned.add(n.rb_tag_id)
            if n.rb_tag_id in state.tags:
                tag_of[n.key] = n.rb_tag_id
                node_of_tag[n.rb_tag_id] = n.key
            else:
                plan.warnings.append(
                    f"'{n.name}': its rekordbox tag {n.rb_tag_id} is gone (deleted in rekordbox?); "
                    "it will be created again")

    deleted: dict[str, str | None] = {}     # deleted node -> live tag id (or None)
    for key, entry in snap.nodes.items():
        if key in graph.nodes:
            continue
        tid = entry.rb_tag_id if entry.rb_tag_id in state.tags else None
        if tid and tid in node_of_tag:      # tag re-claimed by another node
            tid = None
        deleted[key] = tid
        if tid:
            owned.add(tid)
            node_of_tag[tid] = key

    group_of: dict[int, str] = {}           # level -> live managed group id
    for lvl, gid in graph.managed_groups.items():
        owned.add(gid)
        if gid in state.groups:
            group_of[lvl] = gid
    managed_gids = set(group_of.values())

    # -- groups -------------------------------------------------------------
    next_seq = max((g.seq or 0 for g in state.groups.values()), default=0) + 1
    for lvl in sorted(graph.levels()):
        if lvl not in group_of:
            plan.create_groups.append(CreateGroup(lvl, graph.group_name(lvl), next_seq))
            next_seq += 1

    # -- unknown tags in managed groups (R-SYNC-9) ---------------------------
    level_of_gid = {gid: lvl for lvl, gid in group_of.items()}
    for t in state.tags.values():
        if t.group_id in managed_gids and t.id not in node_of_tag:
            plan.unknown_tags.append(
                UnknownTag(t.id, t.name, level_of_gid[t.group_id], state.link_count(t.id)))

    # -- names (OQ-07) ------------------------------------------------------
    final_name = {k: n.name for k, n in graph.nodes.items()}
    for key, tid in tag_of.items():
        app, rb = graph.nodes[key].name, state.tags[tid].name
        if app == rb:
            continue
        prev = snap.nodes[key].name if key in snap.nodes else None
        if prev is None or prev == rb:
            choice: NameChoice | None = "app"          # renamed in the app (or first sync)
        else:
            choice = name_choices.get(key)              # renamed in rekordbox, or both
        if choice == "app":
            plan.renames.append(RenameTag(key, tid, rb, app))
        elif choice == "rekordbox":
            other = graph.by_name(rb)
            if other is not None and other.key != key:
                plan.conflicts.append(NameConflict(key, app, rb))
                plan.warnings.append(f"cannot take rekordbox name '{rb}': '{other.key}' uses it")
            else:
                plan.graph_renames[key] = rb
                final_name[key] = rb
        else:
            plan.conflicts.append(NameConflict(key, app, rb))

    # -- placement + order (OQ-13: alphabetical within each level group) ----
    for lvl in sorted(graph.levels()):
        keys = sorted((k for k, n in graph.nodes.items() if n.level == lvl),
                      key=lambda k: (norm_name(final_name[k]), k))
        target = group_of.get(lvl)
        for i, key in enumerate(keys, start=1):
            tid = tag_of.get(key)
            if tid is None:
                plan.create_tags.append(CreateTag(key, final_name[key], lvl, i))
                continue
            tag = state.tags[tid]
            if target is None or tag.group_id != target:
                plan.moves.append(MoveTag(key, tid, tag.group_id, lvl, i))
            elif tag.seq != i:
                plan.reorders.append(SetSeq(key, tid, i))

    for key, tid in deleted.items():
        if tid:
            plan.delete_tags.append(DeleteTag(key, tid, snap.nodes[key].name))

    # -- tracks (design §4) --------------------------------------------------
    def replacement(node: str, seen: frozenset[str] = frozenset()) -> set[str]:
        """Graph nodes that take a deleted node's place under 'reassign'."""
        out: set[str] = set()
        for p in snap.nodes[node].parents if node in snap.nodes else ():
            if p in graph.nodes:
                out.add(p)
            elif p in deleted and p not in seen:
                out |= replacement(p, seen | {node})
        return out

    snap_tracks = _remap_moved_tracks(snap, state, plan)
    tracks = set(snap_tracks)
    for tr, tids in state.links.items():
        if tids & node_of_tag.keys():
            tracks.add(tr)

    deleted_leaf_tracks: dict[str, int] = {}
    named = _renamed(graph, plan.graph_renames) if plan.graph_renames else graph
    for tr in sorted(tracks):
        if tr not in state.tracks:
            plan.warnings.append(f"track {tr} is no longer in rekordbox; dropped from the snapshot")
            continue
        current = {node_of_tag[t] for t in state.links.get(tr, ()) if t in node_of_tag}
        entry = snap_tracks.get(tr)
        if entry is not None:
            added = current - entry.applied
            removed = entry.applied - current
            leaves = (set(entry.leaves) - removed) | added
        else:
            removed = set()
            leaves = set(current)

        # nodes deleted from the graph (OQ-05)
        for d in [x for x in leaves if x in deleted]:
            leaves.discard(d)
            choice = delete_choices.get(d)
            if choice == "reassign":
                leaves |= replacement(d)
            elif choice is None and entry is not None and d in entry.leaves:
                deleted_leaf_tracks[d] = deleted_leaf_tracks.get(d, 0) + 1
                leaves |= replacement(d)     # placeholder; the plan is blocked anyway
        gone = {x for x in leaves if x not in graph.nodes}
        if gone:
            plan.warnings.append(f"track {tr}: unknown genre(s) {sorted(gone)} dropped")
            leaves -= gone

        leaves = set(graph.minimal(leaves))
        desired = graph.closure(leaves)
        for r in sorted(removed & desired):
            by = tuple(sorted(l for l in leaves if r in graph.ancestors(l)))
            plan.implied_readds.append(ImpliedReAdd(tr, r, by))

        live = {c for c in current if c in graph.nodes}
        for node in sorted(desired - live):
            plan.link_adds.append(AddLink(tr, node))
        for node in sorted(live - desired):
            plan.link_removes.append(RemoveLink(tr, node, tag_of[node]))
        # genres in Comments (R-SYNC-11): on → every tagged track, off → none
        cur = state.tracks[tr].comment
        want = genre_list(named, desired) if genre_comments else ""
        cr = plan_comment(cur, entry.comment if entry else None, want)
        if cr.edited:
            plan.warnings.append(f"track {tr}: the genre list in its comment was edited in "
                                 "rekordbox, so the comment was left alone")
        elif cr.new != cur:
            plan.comments.append(SetComment(tr, cur, cr.new))
        if leaves or cr.suffix:
            plan.tracks[tr] = TrackEntry(frozenset(leaves), desired, state.tracks[tr].path, cr.suffix)

    for d, n in sorted(deleted_leaf_tracks.items()):
        plan.conflicts.append(DeletedLeafConflict(d, snap.nodes[d].name, n))

    # -- the import source group (R-IMP-5 / OQ-19) ---------------------------
    if source_group_id and source_group_id in state.groups and source_group_id not in managed_gids:
        moving_out = {m.tag_id for m in plan.moves if m.from_group == source_group_id}
        deleting = {d.tag_id for d in plan.delete_tags}
        left = [t for t in state.tags.values()
                if t.group_id == source_group_id and t.id not in moving_out | deleting]
        if not left:
            op = DeleteGroup(source_group_id, state.groups[source_group_id].name)
            plan.offer_delete_group = op
            if delete_source_group:
                plan.delete_groups.append(op)
                owned.add(source_group_id)

    # -- genre playlists (R-SYNC-12) -----------------------------------------
    pp = plan_playlists(named, state, snap.playlists, enabled=genre_playlists,
                        folders=playlist_folders)
    plan.create_playlists, plan.update_playlists = pp.creates, pp.updates
    plan.delete_playlists, plan.playlists = pp.deletes, pp.entries
    plan.warnings.extend(pp.warnings)
    owned |= pp.owned

    plan.owned_ids = frozenset(owned)
    return plan


def _renamed(graph: Graph, renames: Mapping[str, str]) -> Graph:
    g = graph.copy()
    for k, name in renames.items():
        g.rename(k, name)
    return g


def _remap_moved_tracks(snap: TaxonomySnapshot, state: LibraryState,
                        plan: Plan) -> dict[str, TrackEntry]:
    """OQ-06: a snapshot track whose ContentID vanished but whose file path now
    belongs to exactly one other track (not itself in the snapshot) is that track."""
    out = dict(snap.tracks)
    missing = [t for t in snap.tracks if t not in state.tracks and snap.tracks[t].path]
    if not missing:
        return out
    by_path: dict[str, list[str]] = {}
    for t in state.tracks.values():
        if t.path:
            by_path.setdefault(t.path, []).append(t.id)
    for old in missing:
        hits = [h for h in by_path.get(snap.tracks[old].path, []) if h not in snap.tracks]
        if len(hits) == 1:
            out[hits[0]] = out.pop(old)
            plan.warnings.append(f"track {old} is now {hits[0]} (same file); snapshot carried over")
    return out
