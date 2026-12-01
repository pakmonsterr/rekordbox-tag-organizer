"""Genre DAG (P3.1; R-GRAPH-2..5, design §3.1, §4).

A node is identified by a stable slug `key`; `name` is what rekordbox shows.
Invariants (checked by `validate` and by every mutation):
- every parent exists                      (design §3.1)
- no cycles; the error names the path      (R-GRAPH-2)
- level(parent) < level(child)             (R-GRAPH-3)
- names unique ignoring case/whitespace    (R-GRAPH-4)

Mutations validate first and leave the graph unchanged on error.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class GraphError(ValueError):
    """One or more invariant violations. `problems` holds (node key or None, message)."""

    def __init__(self, problems: list[tuple[str | None, str]]):
        self.problems = problems
        super().__init__("; ".join(m for _, m in problems))


@dataclass(frozen=True)
class Node:
    key: str
    name: str
    level: int
    parents: tuple[str, ...] = ()
    rb_tag_id: str | None = None
    color: str | None = None   # UI-only display color "#rrggbb"; never sent to rekordbox
    pos: tuple[int, int] | None = None  # UI-only bubble centre [x, y] on the canvas; never sent to rekordbox
    pin: bool = False  # UI-only: the owner placed this bubble, so the layout never moves it


def norm_name(name: str) -> str:
    return " ".join(name.split()).casefold()


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
    return s or "genre"


@dataclass
class Graph:
    nodes: dict[str, Node] = field(default_factory=dict)
    group_prefix: str = "Genre L"
    managed_groups: dict[int, str] = field(default_factory=dict)  # level -> rekordbox group ID
    schema_version: int = 1
    # UI-only extra room around each level's band: level -> (top, bottom, left, right) px.
    # Purely visual; never sent to rekordbox.
    bands: dict[int, tuple[int, int, int, int]] = field(default_factory=dict)

    # --- queries -----------------------------------------------------------

    def __contains__(self, key: str) -> bool:
        return key in self.nodes

    def children(self, key: str) -> list[str]:
        return [n.key for n in self.nodes.values() if key in n.parents]

    def ancestors(self, key: str) -> frozenset[str]:
        """All transitive parents of `key`, excluding `key` itself."""
        out: set[str] = set()
        stack = list(self.nodes[key].parents)
        while stack:
            p = stack.pop()
            if p in out or p not in self.nodes:
                continue
            out.add(p)
            stack.extend(self.nodes[p].parents)
        return frozenset(out)

    def closure(self, keys: Iterable[str]) -> frozenset[str]:
        out: set[str] = set()
        for k in keys:
            out.add(k)
            out |= self.ancestors(k)
        return frozenset(out)

    def minimal(self, keys: Iterable[str]) -> frozenset[str]:
        """Drop every key that is an ancestor of another key in the set."""
        s = set(keys)
        implied: set[str] = set()
        for k in s:
            implied |= self.ancestors(k)
        return frozenset(s - implied)

    def by_rb_tag_id(self) -> dict[str, str]:
        return {n.rb_tag_id: n.key for n in self.nodes.values() if n.rb_tag_id}

    def by_name(self, name: str) -> Node | None:
        n = norm_name(name)
        return next((x for x in self.nodes.values() if norm_name(x.name) == n), None)

    def levels(self) -> set[int]:
        return {n.level for n in self.nodes.values()}

    def group_name(self, level: int) -> str:
        return f"{self.group_prefix}{level}"

    def copy(self) -> "Graph":
        return Graph(dict(self.nodes), self.group_prefix, dict(self.managed_groups),
                     self.schema_version, dict(self.bands))

    # --- validation --------------------------------------------------------

    def _path(self, start: str, goal: str) -> list[str] | None:
        """A parent-chain path start -> ... -> goal (following `parents`), or None."""
        prev: dict[str, str | None] = {start: None}
        queue = [start]
        while queue:
            cur = queue.pop(0)
            if cur == goal:
                path = [cur]
                while prev[path[-1]] is not None:
                    path.append(prev[path[-1]])
                return list(reversed(path))
            for p in self.nodes[cur].parents if cur in self.nodes else ():
                if p not in prev:
                    prev[p] = cur
                    queue.append(p)
        return None

    def _label(self, key: str) -> str:
        return self.nodes[key].name if key in self.nodes else key

    def find_cycle(self) -> list[str] | None:
        """A cycle as [a, b, ..., a] following child -> parent edges, or None."""
        WHITE, GREY, BLACK = 0, 1, 2
        color = {k: WHITE for k in self.nodes}
        stack: list[str] = []

        def visit(k: str) -> list[str] | None:
            color[k] = GREY
            stack.append(k)
            for p in self.nodes[k].parents:
                if p not in self.nodes:
                    continue
                if color[p] == GREY:
                    return stack[stack.index(p):] + [p]
                if color[p] == WHITE and (c := visit(p)):
                    return c
            stack.pop()
            color[k] = BLACK
            return None

        for k in self.nodes:
            if color[k] == WHITE and (c := visit(k)):
                return c
        return None

    def problems(self) -> list[tuple[str | None, str]]:
        out: list[tuple[str | None, str]] = []
        seen: dict[str, str] = {}
        tag_ids: dict[str, str] = {}
        for lvl, sp in self.bands.items():
            if (not isinstance(lvl, int) or lvl < 0 or len(sp) != 4
                    or not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in sp)):
                out.append((None, f"bands: level {lvl!r} needs whole numbers ≥ 0 for top/bottom/left/right"))
        for n in self.nodes.values():
            if not KEY_RE.match(n.key):
                out.append((n.key, f"'{n.key}': key must be lowercase letters, digits and '-'"))
            if not n.name.strip():
                out.append((n.key, f"'{n.key}': name is empty"))
            if not isinstance(n.level, int) or isinstance(n.level, bool) or n.level < 0:
                out.append((n.key, f"'{n.key}': level must be a whole number ≥ 0"))
            if n.color is not None and not COLOR_RE.match(n.color):
                out.append((n.key, f"'{n.name}': color must look like #ff8800"))
            if n.pos is not None and (len(n.pos) != 2 or not all(isinstance(v, int) and not isinstance(v, bool) for v in n.pos)):
                out.append((n.key, f"'{n.name}': pos must be [x, y] whole numbers"))
            if not isinstance(n.pin, bool):
                out.append((n.key, f"'{n.name}': pin must be true or false"))
            nn = norm_name(n.name)
            if nn in seen:
                out.append((n.key, f"duplicate name '{n.name}' (also '{seen[nn]}')"))
            else:
                seen[nn] = n.key
            if n.rb_tag_id:
                if n.rb_tag_id in tag_ids:
                    out.append((n.key, f"rb_tag_id {n.rb_tag_id} used by both "
                                       f"'{tag_ids[n.rb_tag_id]}' and '{n.key}'"))
                tag_ids[n.rb_tag_id] = n.key
            if len(set(n.parents)) != len(n.parents):
                out.append((n.key, f"'{n.name}': a parent is listed twice"))
            for p in n.parents:
                if p not in self.nodes:
                    out.append((n.key, f"'{n.name}': parent '{p}' does not exist"))
        cyc = self.find_cycle()
        if cyc:
            out.append((cyc[0], "cycle: " + " → ".join(self._label(k) for k in reversed(cyc))))
        for n in self.nodes.values():
            for p in n.parents:
                if p in self.nodes and isinstance(n.level, int) and self.nodes[p].level >= n.level:
                    pn = self.nodes[p]
                    out.append((n.key, f"level rule: parent '{pn.name}' (L{pn.level}) must be "
                                       f"above child '{n.name}' (L{n.level})"))
        return out

    def validate(self) -> None:
        probs = self.problems()
        if probs:
            raise GraphError(probs)

    # --- mutations (R-GRAPH-5) ---------------------------------------------

    def _commit(self, candidate: "Graph") -> None:
        candidate.validate()
        self.nodes = candidate.nodes
        self.managed_groups = candidate.managed_groups
        self.bands = candidate.bands

    def add_node(self, name: str, level: int, parents: Iterable[str] = (),
                 key: str | None = None, rb_tag_id: str | None = None) -> str:
        key = key or self._free_key(slugify(name))
        if key in self.nodes:
            raise GraphError([(key, f"key '{key}' already exists")])
        c = self.copy()
        c.nodes[key] = Node(key, name.strip(), level, tuple(parents), rb_tag_id)
        self._commit(c)
        return key

    def _free_key(self, base: str) -> str:
        key, i = base, 2
        while key in self.nodes:
            key, i = f"{base}-{i}", i + 1
        return key

    def rename(self, key: str, name: str) -> None:
        c = self.copy()
        c.nodes[key] = replace(c.nodes[key], name=name.strip())
        self._commit(c)

    def set_level(self, key: str, level: int) -> None:
        c = self.copy()
        c.nodes[key] = replace(c.nodes[key], level=level)
        self._commit(c)

    def set_color(self, key: str, color: str | None) -> None:
        c = self.copy()
        c.nodes[key] = replace(c.nodes[key], color=color.lower() if color else None)
        self._commit(c)

    def set_pos(self, key: str, pos: tuple[int, int] | None) -> None:
        c = self.copy()
        c.nodes[key] = replace(c.nodes[key], pos=None if pos is None else (int(pos[0]), int(pos[1])))
        self._commit(c)

    def set_band(self, level: int, top: int = 0, bottom: int = 0, left: int = 0, right: int = 0) -> None:
        c = self.copy()
        if top or bottom or left or right:
            c.bands[level] = (top, bottom, left, right)
        else:
            c.bands.pop(level, None)
        self._commit(c)

    def set_rb_tag_id(self, key: str, tag_id: str | None) -> None:
        c = self.copy()
        c.nodes[key] = replace(c.nodes[key], rb_tag_id=tag_id)
        self._commit(c)

    def add_edge(self, parent: str, child: str) -> None:
        for k in (parent, child):
            if k not in self.nodes:
                raise GraphError([(k, f"'{k}' does not exist")])
        if parent in self.nodes[child].parents:
            return
        back = self._path(parent, child) if parent != child else [child]
        if back is not None:
            # parent already has child as an ancestor: child → ... → parent → child
            cyc = list(reversed(back)) + [child]
            raise GraphError([(child, "cycle: " + " → ".join(self._label(k) for k in cyc))])
        c = self.copy()
        n = c.nodes[child]
        c.nodes[child] = replace(n, parents=n.parents + (parent,))
        self._commit(c)

    def remove_edge(self, parent: str, child: str) -> None:
        c = self.copy()
        n = c.nodes[child]
        c.nodes[child] = replace(n, parents=tuple(p for p in n.parents if p != parent))
        self._commit(c)

    def delete_node(self, key: str, reconnect_children: bool = True) -> None:
        """Delete a node. Its children inherit its parents if `reconnect_children`.

        Track-level consequences (R-GRAPH-6 / OQ-05) are the planner's job.
        """
        c = self.copy()
        gone = c.nodes.pop(key)
        for k, n in list(c.nodes.items()):
            if key in n.parents:
                ps = [p for p in n.parents if p != key]
                if reconnect_children:
                    ps += [p for p in gone.parents if p not in ps]
                c.nodes[k] = replace(n, parents=tuple(ps))
        self._commit(c)
