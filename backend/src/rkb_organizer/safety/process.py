"""Detect running rekordbox processes (R-SAFE-1, research §5).

The library counts as busy if ANY of these is running:
- anything executing from inside `/Applications/rekordbox */rekordbox.app/`
  (main app, rekordboxAgent + helpers, PSvNFSd, PSvLinkSysMgr, ...)
- the Pioneer updater (`Upmgr rekordbox`, run from ~/Library/.../Pioneer/)
- a rekordbox installer package being opened

Starting point was `pgrep -x rekordbox` (as in djpitnick/rekordbox-relocator,
MIT), widened because rekordbox runs several helper processes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Literal

import psutil

Kind = Literal["app", "agent", "helper", "updater", "installer"]

_APP_BUNDLE_RE = re.compile(r"^/Applications/rekordbox [^/]+/rekordbox\.app/")
_PIONEER_SUPPORT = str(Path.home() / "Library" / "Application Support" / "Pioneer") + "/"


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    name: str
    exe: str
    cmdline: str


@dataclass(frozen=True)
class RekordboxProcess:
    pid: int
    name: str
    kind: Kind
    exe: str


def classify(p: ProcInfo, pioneer_support: str = _PIONEER_SUPPORT) -> Kind | None:
    exe = p.exe or ""
    if _APP_BUNDLE_RE.match(exe):
        if exe.endswith("/Contents/MacOS/rekordbox"):
            return "app"
        if "/rekordboxAgent.app/" in exe:
            return "agent"
        return "helper"
    if exe.startswith(pioneer_support) or p.name.startswith("Upmgr rekordbox"):
        return "updater"
    if "Install_rekordbox" in p.cmdline:
        return "installer"
    return None


def _iter_procs() -> Iterable[ProcInfo]:
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            exe = proc.exe()
        except (psutil.AccessDenied, psutil.ZombieProcess, psutil.NoSuchProcess, OSError):
            exe = ""
        try:
            cmd = " ".join(proc.cmdline())
        except (psutil.AccessDenied, psutil.ZombieProcess, psutil.NoSuchProcess, OSError):
            cmd = ""
        yield ProcInfo(proc.info["pid"], proc.info["name"] or "", exe, cmd)


def find_rekordbox_processes(procs: Iterable[ProcInfo] | None = None) -> list[RekordboxProcess]:
    found = []
    for p in procs if procs is not None else _iter_procs():
        kind = classify(p)
        if kind is not None:
            found.append(RekordboxProcess(p.pid, p.name, kind, p.exe))
    return sorted(found, key=lambda r: (r.kind, r.pid))


def library_busy(procs: Iterable[ProcInfo] | None = None) -> bool:
    return bool(find_rekordbox_processes(procs))
