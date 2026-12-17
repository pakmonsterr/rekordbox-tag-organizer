"""Edits to rekordbox's masterPlaylists6.xml (R-SYNC-12, research §11).

rekordbox lists every playlist a second time in this file, one line each:

    <NODE Id="681631E5" ParentId="1CFFA2AC" Attribute="4" Timestamp="1797458994571" Lib_Type="0" CheckType="0"/>

Id/ParentId are the djmdPlaylist IDs in upper-case hex without leading zeros
("0" = top level); Timestamp is updated_at in epoch milliseconds. New lines are
appended at the end of <PLAYLISTS>, as rekordbox does.

The edit is textual and line-based, so every line the app doesn't own stays
byte for byte as it was (including the file's CRLF line ends). The result is
parsed before it is returned; anything unexpected raises instead of writing.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


class PlaylistXmlError(RuntimeError):
    pass


@dataclass(frozen=True)
class XmlChange:
    op: str                  # "add" | "update" | "remove"
    playlist_id: str
    parent_id: str = "root"
    attribute: int = 0
    timestamp_ms: int = 0


def hex_id(playlist_id: str) -> str:
    return "0" if playlist_id == "root" else f"{int(playlist_id):X}"


def _node_line(c: XmlChange, indent: str) -> str:
    return (f'{indent}<NODE Id="{hex_id(c.playlist_id)}" ParentId="{hex_id(c.parent_id)}" '
            f'Attribute="{c.attribute}" Timestamp="{c.timestamp_ms}" Lib_Type="0" CheckType="0"/>')


def _id_of(line: str) -> str | None:
    m = re.search(r'<NODE\s+Id="([0-9A-Fa-f]+)"', line)
    return m.group(1).upper() if m else None


def apply_changes(text: str, changes: list[XmlChange]) -> str:
    if not changes:
        return text
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    if "<PLAYLISTS/>" in text:          # an empty list: open it up first
        i = next(i for i, ln in enumerate(lines) if "<PLAYLISTS/>" in ln)
        indent = lines[i][: len(lines[i]) - len(lines[i].lstrip())]
        lines[i: i + 1] = [f"{indent}<PLAYLISTS>", f"{indent}</PLAYLISTS>"]
    ends = [i for i, ln in enumerate(lines) if ln.strip() == "</PLAYLISTS>"]
    if len(ends) != 1:
        raise PlaylistXmlError("masterPlaylists6.xml: no single </PLAYLISTS> line")
    nodes = [ln for ln in lines if _id_of(ln)]
    indent = (nodes[0][: len(nodes[0]) - len(nodes[0].lstrip())] if nodes
              else lines[ends[0]][: len(lines[ends[0]]) - len(lines[ends[0]].lstrip())] + "  ")

    index = {}
    for i, ln in enumerate(lines):
        h = _id_of(ln)
        if h:
            index.setdefault(h, []).append(i)
    drop: set[int] = set()
    replace: dict[int, str] = {}
    add: list[str] = []
    for c in changes:
        h = hex_id(c.playlist_id)
        hits = index.get(h, [])
        if c.op == "add":
            if hits:
                raise PlaylistXmlError(f"masterPlaylists6.xml already lists playlist {c.playlist_id}")
            add.append(_node_line(c, indent))
        elif c.op == "update":
            if len(hits) != 1:
                raise PlaylistXmlError(f"masterPlaylists6.xml: playlist {c.playlist_id} listed "
                                       f"{len(hits)} times")
            replace[hits[0]] = _node_line(c, indent)
        elif c.op == "remove":
            drop.update(hits)     # already missing is fine
        else:
            raise ValueError(c.op)
    out: list[str] = []
    for i, ln in enumerate(lines):
        if i == ends[0]:
            out.extend(add)
        if i in drop:
            continue
        out.append(replace.get(i, ln))
    result = nl.join(out)
    try:
        ET.fromstring(result.encode("utf-8"))
    except ET.ParseError as exc:
        raise PlaylistXmlError(f"edited masterPlaylists6.xml does not parse: {exc}") from exc
    return result


def listed(text: str) -> dict[str, tuple[str, int]]:
    """Hex Id -> (hex ParentId, Attribute) for every NODE in the file."""
    root = ET.fromstring(text.encode("utf-8"))
    out = {}
    for n in root.iter("NODE"):
        out[n.get("Id", "").upper()] = (n.get("ParentId", "").upper(), int(n.get("Attribute", "0")))
    return out


def write_changes(path: Path, changes: list[XmlChange]) -> bool:
    """Apply `changes` to the file in place. Returns False if there is no file."""
    if not changes or not path.is_file():
        return False
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    new = apply_changes(text, changes).encode("utf-8")
    import os

    with path.open("r+b") as f:     # in place: the file is never moved or replaced
        f.write(new)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())
    return True
