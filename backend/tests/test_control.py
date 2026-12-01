"""One-click sync: quitting and reopening rekordbox (research §8). All fakes; nothing real is quit."""

from __future__ import annotations

import subprocess

import pytest

from rkb_organizer.safety.control import ControlError, RekordboxControl

RB6 = "/Applications/rekordbox 6/rekordbox.app"


class Fake:
    def __init__(self, running=True, quits_after=3, rc=0, stderr=""):
        self.running, self.left, self.rc, self.stderr = running, quits_after, rc, stderr
        self.calls: list[list[str]] = []
        self.t = 0.0

    def run(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd[0] == "open":
            self.running = True
        return subprocess.CompletedProcess(cmd, self.rc, "", self.stderr)

    def busy(self):
        if self.running and any(c[0] == "osascript" for c in self.calls):
            self.left -= 1
            if self.left <= 0:
                self.running = False
        return self.running

    def sleep(self, s):
        self.t += s

    def control(self, apps=(RB6,), **kw):
        return RekordboxControl(run=self.run, apps=lambda: list(apps), busy=self.busy,
                                sleep=self.sleep, clock=lambda: self.t, **kw)


def test_quit_asks_gracefully_and_waits_until_gone():
    f = Fake()
    c = f.control()
    assert c.quit() == [RB6]
    assert f.calls == [["osascript", "-e", f'tell application "{RB6}" to quit']]
    assert not f.running and c.closed == [RB6]


def test_quit_when_not_running_does_nothing():
    f = Fake(running=False)
    c = f.control()
    assert c.quit() == [] and f.calls == [] and c.closed == []


def test_reopen_opens_only_what_was_closed_then_forgets_it():
    f = Fake()
    c = f.control()
    c.quit()
    assert c.reopen() == [RB6]
    assert f.calls[-1] == ["open", RB6]
    assert c.closed == [] and c.reopen() == []


def test_still_running_after_timeout_is_reported_not_killed():
    f = Fake(quits_after=10**9)
    c = f.control(timeout=5)
    with pytest.raises(ControlError, match="still running after 5 s"):
        c.quit()
    assert all(cmd[0] == "osascript" for cmd in f.calls)  # never kill


def test_automation_permission_denied_explains_where_to_allow():
    f = Fake(rc=1, stderr="execution error: Not authorized to send Apple events to rekordbox. (-1743)")
    with pytest.raises(ControlError, match="Automation"):
        f.control().quit()


def test_only_background_processes_cannot_be_closed():
    f = Fake()
    with pytest.raises(ControlError, match="background processes"):
        f.control(apps=()).quit()
    assert f.calls == []


def test_odd_bundle_paths_are_never_scripted():
    f = Fake()
    with pytest.raises(ControlError):
        f.control(apps=('/Applications/rekordbox 6"; do shell script "x/rekordbox.app',)).quit()
    assert f.calls == []
