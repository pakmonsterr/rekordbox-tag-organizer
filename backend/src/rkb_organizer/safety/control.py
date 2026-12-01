"""Quit and reopen rekordbox for one-click sync (research §8).

Quitting is always the graceful kind, the same as ⌘Q: an Apple Event `quit`, so
rekordbox saves and checkpoints its library itself. It is never force-killed. If
it doesn't go away (a dialog is open, say), we stop and tell the owner.
After the sync, only the apps this server closed are reopened.
"""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass, field
from typing import Callable

from .process import find_rekordbox_processes, library_busy

# Strict on purpose: the path goes into an AppleScript string and an `open` call.
_BUNDLE_RE = re.compile(r"^/Applications/rekordbox [0-9A-Za-z .]+/rekordbox\.app$")
QUIT_TIMEOUT_S = 90.0


class ControlError(RuntimeError):
    """rekordbox couldn't be quit or reopened; the message is for the owner."""


def running_apps() -> list[str]:
    """Bundle paths of running rekordbox main apps (6 and/or 7)."""
    out: list[str] = []
    for p in find_rekordbox_processes():
        if p.kind != "app":
            continue
        bundle = p.exe.split("/Contents/MacOS/")[0]
        if _BUNDLE_RE.match(bundle) and bundle not in out:
            out.append(bundle)
    return out


def _quit_error(stderr: str) -> str:
    if "-1743" in stderr:
        return ("macOS didn't let rkb organizer control rekordbox. Allow it in System Settings → "
                "Privacy & Security → Automation, then try again.")
    return f"asking rekordbox to quit failed: {stderr.strip() or 'unknown error'}"


@dataclass
class RekordboxControl:
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run
    apps: Callable[[], list[str]] = running_apps
    busy: Callable[[], bool] = library_busy
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    timeout: float = QUIT_TIMEOUT_S
    poll: float = 0.5
    closed: list[str] = field(default_factory=list)

    def quit(self) -> list[str]:
        """Ask every running rekordbox to quit and wait until nothing of it is left."""
        if not self.busy():
            return []
        apps = [a for a in self.apps() if _BUNDLE_RE.match(a)]
        if not apps:
            raise ControlError("only rekordbox's background processes (agent, updater or installer) are "
                               "running, and they can't be closed from here. Wait a minute or restart the Mac.")
        for a in apps:
            r = self.run(["osascript", "-e", f'tell application "{a}" to quit'],
                         capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                raise ControlError(_quit_error(r.stderr or ""))
            if a not in self.closed:
                self.closed.append(a)
        deadline = self.clock() + self.timeout
        while self.busy():
            if self.clock() > deadline:
                raise ControlError(f"rekordbox is still running after {int(self.timeout)} s. It may be showing "
                                   "a dialog: answer it in rekordbox (or quit it yourself), then try again.")
            self.sleep(self.poll)
        return apps

    def reopen(self) -> list[str]:
        """Reopen the apps `quit` closed (and nothing else)."""
        opened = []
        for a in self.closed:
            if not _BUNDLE_RE.match(a):
                continue
            r = self.run(["open", a], capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                raise ControlError(f"couldn't reopen {a}: {(r.stderr or '').strip()}")
            opened.append(a)
        self.closed = []
        return opened
