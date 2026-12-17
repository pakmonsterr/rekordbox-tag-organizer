"""Plain dataclasses describing the parts of the library we care about.

Everything above the adapter works on these; nothing outside `rb/` sees SQL.
"""

from __future__ import annotations

from dataclasses import dataclass, field

ROOT_PARENT = "root"


@dataclass(frozen=True)
class TagGroup:
    id: str
    name: str
    seq: int | None


@dataclass(frozen=True)
class Tag:
    id: str
    name: str
    group_id: str
    seq: int | None


@dataclass(frozen=True)
class Track:
    id: str
    title: str | None
    path: str | None
    comment: str = ""     # djmdContent.Commnt ("Comments" in rekordbox)


PL_FOLDER = 1
PL_SMART = 4


@dataclass(frozen=True)
class Playlist:
    """A djmdPlaylist row (playlist, folder or intelligent playlist)."""
    id: str
    name: str
    attribute: int          # 0 playlist, 1 folder, 4 intelligent (smart) playlist
    parent_id: str          # ROOT_PARENT at the top level
    seq: int | None
    smart_list: str | None = None


# Intelligent playlist rules (R-SYNC-12): operators as rekordbox stores them.
OP_CONTAINS = 8
OP_NOT_CONTAINS = 9
Conditions = tuple[tuple[int, str], ...]     # ((operator, value), ...) on Comments


def pl_owner_key(playlist_id: str) -> str:
    """How a playlist row appears in the writer's owned set (tag IDs are bare)."""
    return f"pl:{playlist_id}"


def smart_list_xml(playlist_id: str, conditions: Conditions) -> str:
    """The djmdPlaylist.SmartList value, in the exact form rekordbox writes
    (copied from an intelligent playlist the owner made, research §11): all
    conditions must match, on the Comments field."""
    from xml.sax.saxutils import quoteattr

    conds = "".join(
        f'<CONDITION PropertyName="comments" Operator="{op}" ValueUnit="" '
        f'ValueLeft={quoteattr(value)} ValueRight=""/>' for op, value in conditions)
    return f'<NODE Id="{playlist_id}" LogicalOperator="1" AutomaticUpdate="0">{conds}</NODE>'


@dataclass
class LibraryState:
    """Live (not soft-deleted) My Tag data plus the tracks it references."""

    groups: dict[str, TagGroup] = field(default_factory=dict)
    tags: dict[str, Tag] = field(default_factory=dict)
    # content ID -> set of tag IDs (live links to live tags only)
    links: dict[str, set[str]] = field(default_factory=dict)
    tracks: dict[str, Track] = field(default_factory=dict)
    local_update_count: int = 0
    playlists: dict[str, Playlist] = field(default_factory=dict)

    def group_by_name(self, name: str) -> TagGroup | None:
        return next((g for g in self.groups.values() if g.name == name), None)

    def tags_in_group(self, group_id: str) -> list[Tag]:
        return sorted(
            (t for t in self.tags.values() if t.group_id == group_id),
            key=lambda t: (t.seq if t.seq is not None else 1 << 30, t.name),
        )

    def link_count(self, tag_id: str) -> int:
        return sum(1 for ids in self.links.values() if tag_id in ids)

    @property
    def link_total(self) -> int:
        return sum(len(ids) for ids in self.links.values())
