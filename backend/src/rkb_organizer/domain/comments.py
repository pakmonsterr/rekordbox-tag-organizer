"""Genres in the track's Comments (R-SYNC-11).

When the owner turns it on, every genre-tagged track's rekordbox Comments field
ends with its genre list, most specific first: "#TechHouse #House #Techno #EDM".
Each genre is one word (spaces and punctuation dropped, "&" becomes "And"), so
rekordbox's search box, which splits what you type at spaces, finds one genre:
searching "#MelodicBass" doesn't also find Melodic Trap (research §10).
The owner's own comment text is kept: the list is appended after it, behind
SEP. The app only ever touches the part it appended itself. The snapshot
remembers that exact suffix per track, so it can be replaced or taken off
again later (turning the option off removes it from every track).

If the owner edited the appended part in rekordbox, it no longer matches. Then
the comment is left alone and the planner warns, instead of guessing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .graph import Graph, norm_name

SEP = " | "


_WORD = re.compile(r"[^\W_]+")


def genre_token(name: str) -> str:
    """"Melodic Bass" -> "#MelodicBass", "Drum & Bass" -> "#DrumAndBass"."""
    words = _WORD.findall(name.replace("&", " and "))
    return "#" + "".join(w[:1].upper() + w[1:] for w in words)


def genre_list(graph: Graph, nodes: set[str] | frozenset[str]) -> str:
    """Most specific (deepest level) first, then alphabetical."""
    ns = sorted((graph.nodes[k] for k in nodes if k in graph.nodes),
                key=lambda n: (-n.level, norm_name(n.name), n.key))
    out: list[str] = []
    for n in ns:
        t = genre_token(n.name)
        if len(t) > 1 and t not in out:
            out.append(t)
    return " ".join(out)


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
