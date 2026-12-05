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


@dataclass
class LibraryState:
    """Live (not soft-deleted) My Tag data plus the tracks it references."""

    groups: dict[str, TagGroup] = field(default_factory=dict)
    tags: dict[str, Tag] = field(default_factory=dict)
    # content ID -> set of tag IDs (live links to live tags only)
    links: dict[str, set[str]] = field(default_factory=dict)
    tracks: dict[str, Track] = field(default_factory=dict)
    local_update_count: int = 0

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
