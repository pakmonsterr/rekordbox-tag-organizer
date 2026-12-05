"""Genres in the track's Comments (R-SYNC-11).

When the owner turns it on, every genre-tagged track's rekordbox Comments field
ends with its genre list, most specific first: "[Tech House] [House] [Techno] [EDM]".
Each name is bracketed so an intelligent playlist's "Comments contains [House]"
matches House exactly, not Bass House or House Music (research §10).
The owner's own comment text is kept: the list is appended after it, behind
SEP. The app only ever touches the part it appended itself. The snapshot
remembers that exact suffix per track, so it can be replaced or taken off
again later (turning the option off removes it from every track).

If the owner edited the appended part in rekordbox, it no longer matches. Then
the comment is left alone and the planner warns, instead of guessing.
"""

from __future__ import annotations

from dataclasses import dataclass

from .graph import Graph, norm_name

SEP = " | "


def genre_list(graph: Graph, nodes: set[str] | frozenset[str]) -> str:
    """Most specific (deepest level) first, then alphabetical."""
    ns = sorted((graph.nodes[k] for k in nodes if k in graph.nodes),
                key=lambda n: (-n.level, norm_name(n.name), n.key))
    return " ".join(f"[{n.name}]" for n in ns)


@dataclass(frozen=True)
class CommentResult:
    new: str               # the comment to write (== current when nothing changes)
    suffix: str | None     # what the app has appended after this sync (None = nothing)
    edited: bool = False   # the app's old suffix was changed in rekordbox; left alone


def plan_comment(current: str, old_suffix: str | None, genres: str) -> CommentResult:
    """`genres` is the wanted list ("" = none: take ours off)."""
    if old_suffix:
        if current.endswith(old_suffix):
            base = current[: len(current) - len(old_suffix)]
        elif old_suffix.removeprefix(SEP) in current:
            return CommentResult(current, old_suffix, edited=True)
        else:
            base = current   # ours is gone (deleted, or the file's tags were reloaded)
    else:
        base = current
    if not genres:
        return CommentResult(base, None)
    if base.strip():
        base = base.rstrip()
        return CommentResult(base + SEP + genres, SEP + genres)
    return CommentResult(base + genres, genres)
