"""P1.6: process paths observed with rekordbox 6.8.8 running (research §5)."""

from __future__ import annotations

from rkb_organizer.safety.process import ProcInfo, classify, find_rekordbox_processes, library_busy

RB6 = "/Applications/rekordbox 6/rekordbox.app/Contents/MacOS"
SUPPORT = "/Users/x/Library/Application Support/Pioneer/"

OBSERVED = [
    ProcInfo(22305, "rekordbox", f"{RB6}/rekordbox", ""),
    ProcInfo(22322, "rekordboxAgent", f"{RB6}/rekordboxAgent.app/Contents/MacOS/rekordboxAgent", ""),
    ProcInfo(
        22325,
        "rekordboxAgent Helper (GPU)",
        f"{RB6}/rekordboxAgent.app/Contents/Frameworks/rekordboxAgent Helper (GPU).app/Contents/MacOS/rekordboxAgent Helper (GPU)",
        "--type=gpu-process",
    ),
    ProcInfo(22372, "PSvNFSd", f"{RB6}/PSvNFSd.app/Contents/MacOS/PSvNFSd", ""),
    ProcInfo(22385, "PSvLinkSysMgr", f"{RB6}/PSvLinkSysMgr.app/Contents/MacOS/PSvLinkSysMgr", ""),
    ProcInfo(
        3666,
        "Upmgr rekordbox",
        f"{SUPPORT}rekordbox6/Upmgr rekordbox temp/Contents/MacOS/Upmgr rekordbox.app/Contents/MacOS/Upmgr rekordbox",
        "",
    ),
    ProcInfo(6547, "open", "/usr/bin/open", "open -W -n /Users/x/Library/Caches/Upmgr rekordbox/Install_rekordbox_6_8_8_0308.pkg"),
]

UNRELATED = [
    ProcInfo(1, "launchd", "/sbin/launchd", ""),
    ProcInfo(2, "Finder", "/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder", ""),
    ProcInfo(3, "python", "/opt/homebrew/bin/python3", "python rekordbox_notes.py"),
    ProcInfo(4, "Spotify", "/Applications/Spotify.app/Contents/MacOS/Spotify", ""),
    ProcInfo(5, "secret", "", ""),  # AccessDenied -> empty exe
]


def test_observed_kinds():
    kinds = [classify(p, SUPPORT) for p in OBSERVED]
    assert kinds == ["app", "agent", "agent", "helper", "helper", "updater", "installer"]


def test_rekordbox7_bundle_matches():
    p = ProcInfo(9, "rekordbox", "/Applications/rekordbox 7/rekordbox.app/Contents/MacOS/rekordbox", "")
    assert classify(p) == "app"


def test_unrelated_processes_ignored():
    assert all(classify(p, SUPPORT) is None for p in UNRELATED)
    assert not library_busy(UNRELATED)


def test_agent_alone_still_counts_as_busy():
    agent_only = [OBSERVED[1]]
    assert library_busy(agent_only)
    assert [r.kind for r in find_rekordbox_processes(agent_only)] == ["agent"]
