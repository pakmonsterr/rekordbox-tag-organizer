"""Import proposal (R-IMP-1, R-IMP-1a; OQ-04/21/22). Pure: proposes, never saves.

Every tag in the source group ("Genre") is proposed as a node except the
excluded non-genre tags. Two level-0 roots, `EDM` and `non-EDM`. A tag named
`nEDM - x` becomes `x` under non-EDM; every other tag goes under EDM at level 1.
Imported nodes keep their rekordbox tag IDs (R-IMP-2).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ..rb.models import LibraryState
from .graph import Graph, slugify

DEFAULT_EXCLUDE = ("[archived]", "[fx]")
NEDM = re.compile(r"^\s*nEDM\s*-\s*(.+?)\s*$", re.IGNORECASE)


def propose_graph(
    state: LibraryState,
    source_group: str = "Genre",
    exclude: Iterable[str] = DEFAULT_EXCLUDE,
    group_prefix: str = "Genre L",
) -> tuple[Graph, str | None]:
    """Return (proposed graph, source group ID or None if the group doesn't exist)."""
    g = Graph(group_prefix=group_prefix)
    grp = state.group_by_name(source_group)
    if grp is None:
        return g, None
    skip = {e.casefold() for e in exclude}
    g.add_node("EDM", 0, key="edm")
    g.add_node("non-EDM", 0, key="non-edm")
    for t in state.tags_in_group(grp.id):
        if t.name.strip().casefold() in skip:
            continue
        m = NEDM.match(t.name)
        name, parent = (m.group(1), "non-edm") if m else (t.name.strip(), "edm")
        g.add_node(name, 1, [parent], key=g._free_key(slugify(name)), rb_tag_id=t.id)
    return g, grp.id
