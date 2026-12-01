"""`genres.yaml` load/save (P3.2; R-GRAPH-1, design §3.1, future.md hooks).

Round-trip editing with ruamel.yaml: the loaded document is kept, and `save`
patches only what changed in the graph, so hand-written comments, key order
and formatting survive (R-GRAPH-1 AC: "saving changes only what was edited").
Load errors carry 1-based line numbers.
"""

from __future__ import annotations

import io
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import MarkedYAMLError

from .graph import Graph, GraphError, Node

SCHEMA_VERSION = 1


SIDES = ("top", "bottom", "left", "right")


class GraphFileError(ValueError):
    def __init__(self, path: Path | None, problems: list[tuple[int | None, str]]):
        self.path = path
        self.problems = problems  # (line or None, message)
        where = str(path) if path else "<yaml>"
        super().__init__("\n".join(
            f"{where}:{line}: {msg}" if line else f"{where}: {msg}" for line, msg in problems
        ))


def _yaml() -> YAML:
    y = YAML()  # round-trip mode
    y.preserve_quotes = True
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 4096
    return y


def _line(m, key) -> int | None:
    try:
        return m.lc.key(key)[0] + 1
    except Exception:
        return None


def atomic_write_text(path: Path, text: str) -> None:
    """Write via a temp file in the same dir + fsync + rename (crash-safe)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass
class GraphFile:
    graph: Graph
    doc: CommentedMap
    path: Path | None = None

    # --- load ----------------------------------------------------------------

    @classmethod
    def loads(cls, text: str, path: Path | None = None) -> "GraphFile":
        try:
            doc = _yaml().load(text)
        except MarkedYAMLError as e:
            mark = e.problem_mark or e.context_mark
            raise GraphFileError(path, [(mark.line + 1 if mark else None,
                                         f"YAML syntax: {e.problem or e.context}")]) from None
        if doc is None:
            doc = CommentedMap()
        if not isinstance(doc, CommentedMap):
            raise GraphFileError(path, [(1, "top level must be a mapping")])
        probs: list[tuple[int | None, str]] = []

        ver = doc.get("schema_version", SCHEMA_VERSION)
        if ver != SCHEMA_VERSION:
            probs.append((_line(doc, "schema_version"),
                          f"unsupported schema_version {ver!r} (expected {SCHEMA_VERSION})"))
        prefix = doc.get("group_prefix", "Genre L")
        if not isinstance(prefix, str) or not prefix.strip():
            probs.append((_line(doc, "group_prefix"), "group_prefix must be a non-empty string"))
            prefix = "Genre L"

        managed: dict[int, str] = {}
        mg = doc.get("managed_groups") or {}
        if not isinstance(mg, dict):
            probs.append((_line(doc, "managed_groups"), "managed_groups must be a mapping"))
            mg = {}
        for lvl, gid in mg.items():
            if not isinstance(lvl, int) or isinstance(lvl, bool) or gid is None:
                probs.append((_line(mg, lvl), f"managed_groups: bad entry {lvl!r}: {gid!r}"))
            else:
                managed[lvl] = str(gid)

        bands: dict[int, tuple[int, int, int, int]] = {}
        rb = doc.get("bands") or {}
        if not isinstance(rb, dict):
            probs.append((_line(doc, "bands"), "bands must be a mapping of level -> {top, bottom, left, right}"))
            rb = {}
        for lvl, sp in rb.items():
            ok = isinstance(lvl, int) and not isinstance(lvl, bool) and isinstance(sp, dict) and not (set(sp) - set(SIDES))
            vals = tuple(sp.get(k, 0) for k in SIDES) if ok else ()
            if not ok or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 for v in vals):
                probs.append((_line(rb, lvl), f"bands: level {lvl!r} needs top/bottom/left/right numbers ≥ 0"))
                continue
            bands[lvl] = tuple(round(v) for v in vals)  # type: ignore[assignment]

        nodes: dict[str, Node] = {}
        lines: dict[str, int | None] = {}
        raw_nodes = doc.get("nodes") or {}
        if not isinstance(raw_nodes, dict):
            probs.append((_line(doc, "nodes"), "nodes must be a mapping"))
            raw_nodes = {}
        for key, spec in raw_nodes.items():
            ln = _line(raw_nodes, key)
            key = str(key)
            lines[key] = ln
            if not isinstance(spec, dict):
                probs.append((ln, f"node '{key}' must be a mapping"))
                continue
            unknown = set(spec) - {"name", "level", "parents", "rb_tag_id", "color", "pos", "pin"}
            if unknown:
                probs.append((ln, f"node '{key}': unknown field(s) {sorted(unknown)}"))
            name = spec.get("name", key)
            level = spec.get("level")
            parents = spec.get("parents") or []
            tag = spec.get("rb_tag_id")
            color = spec.get("color")
            pos = spec.get("pos")
            pin = spec.get("pin", False)
            if not isinstance(name, str):
                probs.append((_line(spec, "name") or ln, f"node '{key}': name must be text"))
                continue
            if not isinstance(level, int) or isinstance(level, bool):
                probs.append((_line(spec, "level") or ln, f"node '{key}': level must be a whole number"))
                continue
            if not isinstance(parents, list) or not all(isinstance(p, str) for p in parents):
                probs.append((_line(spec, "parents") or ln, f"node '{key}': parents must be a list of keys"))
                continue
            if color is not None and not isinstance(color, str):
                probs.append((_line(spec, "color") or ln, f"node '{key}': color must be text like '#ff8800'"))
                continue
            if pos is not None:
                if (not isinstance(pos, list) or len(pos) != 2
                        or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in pos)):
                    probs.append((_line(spec, "pos") or ln, f"node '{key}': pos must be [x, y] numbers"))
                    continue
                pos = (round(pos[0]), round(pos[1]))
            if not isinstance(pin, bool):
                probs.append((_line(spec, "pin") or ln, f"node '{key}': pin must be true or false"))
                continue
            nodes[key] = Node(key, name, level, tuple(parents),
                              None if tag is None else str(tag), color, pos, pin)
        if probs:
            raise GraphFileError(path, probs)

        graph = Graph(nodes, prefix, managed, ver, {k: v for k, v in bands.items() if any(v)})
        gprobs = graph.problems()
        if gprobs:
            raise GraphFileError(path, [(lines.get(k) if k else None, m) for k, m in gprobs])
        return cls(graph, doc, path)

    @classmethod
    def load(cls, path: Path) -> "GraphFile":
        return cls.loads(path.read_text(encoding="utf-8"), path)

    @classmethod
    def new(cls, graph: Graph | None = None, path: Path | None = None) -> "GraphFile":
        doc = CommentedMap()
        doc["schema_version"] = SCHEMA_VERSION
        doc["group_prefix"] = (graph.group_prefix if graph else "Genre L")
        doc["managed_groups"] = CommentedMap()
        doc["nodes"] = CommentedMap()
        gf = cls(graph or Graph(), doc, path)
        return gf

    # --- save ----------------------------------------------------------------

    def _sync_doc(self) -> None:
        g, doc = self.graph, self.doc
        g.validate()
        if doc.get("schema_version") != g.schema_version:
            doc["schema_version"] = g.schema_version
        if doc.get("group_prefix") != g.group_prefix:
            doc["group_prefix"] = g.group_prefix

        cur_bands = {k: tuple(round(v.get(s, 0)) for s in SIDES) for k, v in (doc.get("bands") or {}).items()}
        if cur_bands != g.bands:
            if not g.bands:
                doc.pop("bands", None)
            else:
                bm = CommentedMap()
                for lvl in sorted(g.bands):
                    sp = CommentedMap((s, v) for s, v in zip(SIDES, g.bands[lvl]) if v)
                    sp.fa.set_flow_style()
                    bm[lvl] = sp
                if "bands" in doc:
                    doc["bands"] = bm
                else:  # keep it next to the other top-level settings, before nodes
                    doc.insert(list(doc).index("nodes") if "nodes" in doc else len(doc), "bands", bm)

        mg = doc.get("managed_groups")
        if not isinstance(mg, CommentedMap):
            mg = doc["managed_groups"] = CommentedMap()
        for lvl in [k for k in mg if k not in g.managed_groups]:
            del mg[lvl]
        for lvl in sorted(g.managed_groups):
            if str(mg.get(lvl)) != g.managed_groups[lvl] or mg.get(lvl) is None:
                mg[lvl] = g.managed_groups[lvl]

        nodes = doc.get("nodes")
        if not isinstance(nodes, CommentedMap):
            nodes = doc["nodes"] = CommentedMap()
        for key in [k for k in nodes if str(k) not in g.nodes]:
            del nodes[key]
        for key, n in g.nodes.items():
            spec = nodes.get(key)
            if not isinstance(spec, CommentedMap):
                spec = CommentedMap()
                spec["name"] = n.name
                spec["level"] = n.level
                spec["parents"] = _flow(n.parents)
                if n.rb_tag_id:
                    spec["rb_tag_id"] = n.rb_tag_id
                if n.color:
                    spec["color"] = n.color
                if n.pos is not None:
                    spec["pos"] = _flow(list(n.pos))
                if n.pin:
                    spec["pin"] = True
                nodes[key] = spec
                continue
            if spec.get("name", key) != n.name:
                spec["name"] = n.name
            if spec.get("level") != n.level:
                spec["level"] = n.level
            if tuple(spec.get("parents") or ()) != n.parents:
                old = spec.get("parents")
                spec["parents"] = _flow(n.parents, like=old)
            cur_tag = spec.get("rb_tag_id")
            if (None if cur_tag is None else str(cur_tag)) != n.rb_tag_id:
                if n.rb_tag_id is None:
                    spec["rb_tag_id"] = None
                else:
                    spec["rb_tag_id"] = n.rb_tag_id
            if spec.get("color") != n.color:
                if n.color is None:
                    del spec["color"]
                else:
                    spec["color"] = n.color
            cur_pos = spec.get("pos")
            if (None if cur_pos is None else tuple(cur_pos)) != n.pos:
                if n.pos is None:
                    del spec["pos"]
                else:
                    spec["pos"] = _flow(list(n.pos), like=cur_pos)
            if bool(spec.get("pin", False)) != n.pin:
                if n.pin:
                    spec["pin"] = True
                else:
                    del spec["pin"]

    def dumps(self) -> str:
        self._sync_doc()
        buf = io.StringIO()
        _yaml().dump(self.doc, buf)
        return buf.getvalue()

    def save(self, path: Path | None = None) -> Path:
        path = path or self.path
        if path is None:
            raise ValueError("no path to save to")
        atomic_write_text(path, self.dumps())
        self.path = path
        return path


def _flow(items, like=None) -> CommentedSeq:
    s = CommentedSeq(items)
    block = isinstance(like, CommentedSeq) and like and not like.fa.flow_style()
    if not block:
        s.fa.set_flow_style()
    return s


__all__ = ["GraphError", "GraphFile", "GraphFileError", "atomic_write_text"]
