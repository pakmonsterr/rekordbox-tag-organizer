"""P5 HTTP API: every endpoint, on library copies (rekordbox process check mocked)."""

from __future__ import annotations

import asyncio
import hashlib
import plistlib
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rkb_organizer import api, server
from rkb_organizer.config import Paths
from rkb_organizer.rb import adapter
from rkb_organizer.rb.writer import LibraryWriter

from .dbutil import KEY

H = {"X-RKB": "1"}


@pytest.fixture
def apps(tmp_path: Path) -> dict[str, Path]:
    out = {}
    for name, ver in (("rekordbox6", "6.8.8.0308"), ("rekordbox7", "7.2.14.0323")):
        app = tmp_path / "Applications" / f"{name}.app"
        (app / "Contents").mkdir(parents=True)
        with (app / "Contents" / "Info.plist").open("wb") as f:
            plistlib.dump({"CFBundleShortVersionString": ver}, f)
        out[name] = app
    return out


class Env:
    def __init__(self, live_copy: Path, tmp_path: Path, apps):
        self.paths = Paths(library_dir=live_copy.parent, data_dir=tmp_path / "data")
        self.running = False
        self.stopped = 0
        self.state = api.AppState(self.paths, busy=lambda: self.running, apps=apps,
                                  on_shutdown=self._stop, idle_check=3600)
        self.client = TestClient(api.create_app(self.state), base_url="http://127.0.0.1:47821")

    def _stop(self):
        self.stopped += 1

    def lib_hash(self):
        return {f.name: hashlib.sha256(f.read_bytes()).hexdigest()
                for f in sorted(self.paths.library_dir.iterdir()) if f.name.startswith("master.db")}

    def get(self, url, **kw):
        return self.client.get(url, **kw)

    def post(self, url, **kw):
        return self.client.post(url, headers=H, **kw)

    def put(self, url, **kw):
        return self.client.put(url, headers=H, **kw)

    def approve_and_import(self):
        assert self.post("/api/compat/approve").status_code == 200
        prop = self.get("/api/import/proposal").json()
        r = self.post("/api/import", json={"nodes": prop["nodes"], "source_group_id": prop["source_group_id"]})
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture
def env(live_copy: Path, tmp_path: Path, apps) -> Env:
    return Env(live_copy, tmp_path, apps)


# --- hardening -------------------------------------------------------------------

def test_foreign_host_rejected(env: Env):
    assert env.client.get("/api/health", headers={"host": "evil.example:47821"}).status_code == 403
    assert env.client.get("/api/health", headers={"host": "localhost:47821"}).status_code == 200
    assert env.client.get("/api/health", headers={"host": "[::1]:47821"}).status_code == 200


def test_writes_need_custom_header(env: Env):
    assert env.client.post("/api/compat/approve").status_code == 403
    assert not env.paths.compat_baseline.exists()
    r = env.client.options("/api/sync/preview", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "::", "example.com"])
def test_server_refuses_non_loopback(host):
    with pytest.raises(server.NotLoopback):
        server.build_server(host=host)


def test_server_accepts_loopback(tmp_path: Path):
    p = Paths(tmp_path / "lib", tmp_path / "data")
    for h in ("127.0.0.1", "localhost", "::1"):
        s = server.build_server(host=h, port=1, paths=p)
        assert s.config.host in ("127.0.0.1", "::1")


# --- lifecycle --------------------------------------------------------------------

def test_health_and_quit(env: Env):
    assert env.get("/api/health").json()["ok"] is True
    with env.client:  # run the lifespan so call_later fires on the loop
        assert env.post("/api/quit").json() == {"ok": True}
        time.sleep(0.4)
    assert env.stopped == 1


def test_idle_shutdown_with_short_timer(env: Env):
    env.state.idle_timeout = 0.2
    env.state.idle_check = 0.05

    async def run():
        task = asyncio.create_task(api._idle_watch(env.state))
        await asyncio.wait_for(task, 2)

    env.state.touch()
    asyncio.run(run())
    assert env.stopped == 1


def test_requests_keep_server_alive(env: Env):
    env.state.last_seen = 0
    env.get("/api/health")
    assert time.monotonic() - env.state.last_seen < 1


# --- status / compat ----------------------------------------------------------------

def test_status_and_approve(env: Env):
    s = env.get("/api/status").json()
    assert s["writable"] is False and s["reason"] == "no approved baseline yet"
    assert s["graph_exists"] is False and s["rekordbox_running"] is False
    assert s["fingerprint"]["decrypt_ok"] is True
    assert env.post("/api/compat/approve").json()["ok"]
    s = env.get("/api/status").json()
    assert s["writable"] is True and s["baseline"] == s["fingerprint"]
    env.running = True
    assert env.get("/api/status").json()["rekordbox_running"] is True


# --- import + graph -------------------------------------------------------------------

def test_import_flow(env: Env):
    assert env.get("/api/graph").status_code == 404
    prop = env.get("/api/import/proposal").json()
    assert len(prop["nodes"]) == 30 and prop["graph_exists"] is False
    g = env.approve_and_import()
    assert env.get("/api/status").json()["graph_exists"] is True
    assert {n["key"] for n in g["nodes"]} == {n["key"] for n in prop["nodes"]}
    r = env.post("/api/import", json={"nodes": prop["nodes"]})
    assert r.status_code == 409
    bad = [dict(prop["nodes"][0], rb_tag_id="999999")]
    assert env.post("/api/import", json={"nodes": bad, "overwrite": True}).status_code == 422


def test_graph_put_validates_and_protects_ownership(env: Env):
    env.approve_and_import()
    g = env.get("/api/graph").json()
    nodes = g["nodes"]
    kpop = next(n for n in nodes if n["key"] == "kpop")

    # rename + add a node; client-sent rb_tag_id is ignored
    edited = [dict(n, name="K-pop") if n["key"] == "kpop" else n for n in nodes]
    edited.append({"key": "house", "name": "house", "level": 1, "parents": ["edm"], "rb_tag_id": "1"})
    r = env.put("/api/graph", json={"version": g["version"], "nodes": edited})
    assert r.status_code == 200, r.text
    out = {n["key"]: n for n in r.json()["nodes"]}
    assert out["kpop"]["name"] == "K-pop" and out["kpop"]["rb_tag_id"] == kpop["rb_tag_id"]
    assert out["house"]["rb_tag_id"] is None

    # stale version → 409
    assert env.put("/api/graph", json={"version": g["version"], "nodes": edited}).status_code == 409

    # cycle / level rule → 422 with problems
    v = r.json()["version"]
    cyc = [dict(n, parents=["kpop"]) if n["key"] == "non-edm" else n for n in r.json()["nodes"]]
    r2 = env.put("/api/graph", json={"version": v, "nodes": cyc})
    assert r2.status_code == 422
    assert any("level rule" in p["message"] or "cycle" in p["message"]
               for p in r2.json()["detail"]["problems"])
    assert env.get("/api/graph").json()["version"] == v  # file unchanged


def test_graph_counts(env: Env):
    env.approve_and_import()
    c = env.get("/api/graph", params={"counts": True}).json()["counts"]
    assert c["edm"]["closure"] == 101 and c["tech-house"]["leaf"] == 24


def test_library_tags_classification(env: Env):
    lt = env.get("/api/library/tags").json()
    assert {g["name"] for g in lt["groups"]} >= {"Genre", "Elements", "Situation", "pools"}
    assert all(t["class"] == "foreign" for g in lt["groups"] for t in g["tags"])
    env.approve_and_import()
    lt = env.get("/api/library/tags").json()
    genre = next(g for g in lt["groups"] if g["name"] == "Genre")
    classes = {t["name"]: t["class"] for t in genre["tags"]}
    assert classes["tech house"] == "managed" and classes["[fx]"] == "foreign"


# --- sync -----------------------------------------------------------------------------

def test_preview_commit_log_restore(env: Env):
    env.approve_and_import()
    before = env.lib_hash()
    pv = env.post("/api/sync/preview").json()
    assert pv["can_commit"] and pv["summary"]["links_added"] == 142
    assert pv["offer_delete_group"] is None
    assert any(t["op"] == "rename" and t["new"] == "kpop" for t in pv["tag_ops"])
    assert sum(len(t["add"]) for t in pv["tracks"]) == 142
    assert env.lib_hash() == before

    assert env.post("/api/sync/commit/nope").status_code == 404
    r = env.post(f"/api/sync/commit/{pv['plan_id']}")
    assert r.status_code == 200, r.text
    assert r.json()["result"] == "OK"
    after_sync = env.lib_hash()
    assert after_sync != before
    assert env.post("/api/sync/preview").json()["noop"] is True

    log = env.get("/api/sync/log").json()["entries"]
    assert log[0]["result"] == "OK" and log[0]["restorable"]
    graph_after = env.paths.graph_file.read_text()

    assert env.post(f"/api/restore/{log[0]['id']}", json={}).status_code == 400
    env.running = True
    assert env.post(f"/api/restore/{log[0]['id']}", json={"confirm": True}).status_code == 409
    env.running = False
    r = env.post(f"/api/restore/{log[0]['id']}", json={"confirm": True})
    assert r.status_code == 200, r.text
    assert env.lib_hash() == before                      # database back to pre-sync
    assert not env.paths.snapshot_file.exists()          # snapshot back to "never synced"
    assert env.paths.graph_file.read_text() != graph_after  # graph back to pre-sync (no IDs for EDM)
    assert env.post("/api/sync/preview").json()["summary"]["links_added"] == 142
    assert env.get("/api/sync/log").json()["entries"][0]["result"] == "RESTORED"
    assert env.post("/api/restore/99", json={"confirm": True}).status_code == 404


def test_commit_refused_while_running_or_changed(env: Env):
    env.approve_and_import()
    pv = env.post("/api/sync/preview").json()
    env.running = True
    r = env.post(f"/api/sync/commit/{pv['plan_id']}")
    assert r.status_code == 409 and "running" in r.json()["detail"]["error"]
    env.running = False
    s = adapter.read_live_state(env.paths.library_dir, KEY)
    track = next(t for t in sorted(s.tracks) if t not in s.links)
    tag = next(t.id for t in s.tags.values() if t.name == "trance")
    with LibraryWriter.session(env.paths.library_dir / "master.db", KEY) as w:
        w.add_link(track, tag)
    r = env.post(f"/api/sync/commit/{pv['plan_id']}")
    assert r.status_code == 409 and "changed" in r.json()["detail"]["error"]


def test_conflict_resolution_and_adopt(env: Env):
    env.approve_and_import()
    pv = env.post("/api/sync/preview").json()
    env.post(f"/api/sync/commit/{pv['plan_id']}")
    g = env.get("/api/graph").json()
    trance = next(n for n in g["nodes"] if n["key"] == "trance")["rb_tag_id"]
    l1 = g["managed_groups"]["1"]
    with LibraryWriter.session(env.paths.library_dir / "master.db", KEY) as w:
        w.rename(trance, "uplifting trance")
        new = w.create_tag("garage", l1, 99)
    pv = env.post("/api/sync/preview").json()
    assert pv["conflicts"] == [{"type": "name", "node": "trance", "app_name": "trance",
                                "rb_name": "uplifting trance"}]
    assert [u["name"] for u in pv["unknown_tags"]] == ["garage"]
    assert not pv["can_commit"]

    r = env.post("/api/graph/adopt", json={"tag_id": new, "parents": ["edm"]})
    assert r.status_code == 200, r.text
    assert env.post("/api/graph/adopt", json={"tag_id": new}).status_code == 409
    foreign = next(t["id"] for gr in env.get("/api/library/tags").json()["groups"]
                   if gr["name"] == "Elements" for t in gr["tags"])
    assert env.post("/api/graph/adopt", json={"tag_id": foreign}).status_code == 409

    pv = env.post("/api/sync/preview", json={"name_choices": {"trance": "rekordbox"}}).json()
    assert pv["can_commit"] and not pv["unknown_tags"]
    assert env.post(f"/api/sync/commit/{pv['plan_id']}").json()["result"] == "OK"
    names = {n["key"]: n["name"] for n in env.get("/api/graph").json()["nodes"]}
    assert names["trance"] == "uplifting trance" and names["garage"] == "garage"


def test_choices_are_stored_and_used(env: Env):
    env.approve_and_import()
    assert env.get("/api/sync/choices").json() == {"name_choices": {}, "delete_choices": {}}
    r = env.put("/api/sync/choices", json={"name_choices": {"trance": "rekordbox"}, "delete_choices": {}})
    assert r.status_code == 200
    assert env.get("/api/sync/choices").json()["name_choices"] == {"trance": "rekordbox"}
    pv = env.post("/api/sync/preview").json()
    env.post(f"/api/sync/commit/{pv['plan_id']}")
    assert env.get("/api/sync/choices").json()["name_choices"] == {}  # consumed


def test_copy_is_never_busy(tmp_path: Path):
    st = api.AppState(Paths(tmp_path / "lib", tmp_path / "data"))
    assert st.busy() is False


def test_graph_color(env: Env):
    env.approve_and_import()
    g = env.get("/api/graph").json()
    nodes = [dict(n, color="#3366FF") if n["key"] == "kpop" else n for n in g["nodes"]]
    r = env.put("/api/graph", json={"version": g["version"], "nodes": nodes})
    assert r.status_code == 200
    assert next(n for n in r.json()["nodes"] if n["key"] == "kpop")["color"] == "#3366ff"
    assert "color: '#3366ff'" in env.paths.graph_file.read_text()
    bad = [dict(n, color="blue") if n["key"] == "kpop" else n for n in r.json()["nodes"]]
    assert env.put("/api/graph", json={"version": r.json()["version"], "nodes": bad}).status_code == 422


def test_graph_pos(env: Env):
    env.approve_and_import()
    g = env.get("/api/graph").json()
    nodes = [dict(n, pos=[10.4, 52.6]) if n["key"] == "kpop" else n for n in g["nodes"]]
    r = env.put("/api/graph", json={"version": g["version"], "nodes": nodes})
    assert r.status_code == 200
    assert next(n for n in r.json()["nodes"] if n["key"] == "kpop")["pos"] == [10, 53]
    assert "pos: [10, 53]" in env.paths.graph_file.read_text()
    # bubble centres can be anywhere, negative too; pin marks a hand-placed bubble
    moved = [dict(n, pos=[-140, -5], pin=True) if n["key"] == "kpop" else n for n in r.json()["nodes"]]
    r = env.put("/api/graph", json={"version": r.json()["version"], "nodes": moved})
    assert r.status_code == 200
    kp = next(n for n in r.json()["nodes"] if n["key"] == "kpop")
    assert (kp["pos"], kp["pin"]) == ([-140, -5], True)
    assert "pos: [-140, -5]\n    pin: true" in env.paths.graph_file.read_text()
    bad = [dict(n, pos=[1, 2, 3]) if n["key"] == "kpop" else n for n in r.json()["nodes"]]
    assert env.put("/api/graph", json={"version": r.json()["version"], "nodes": bad}).status_code == 422
    # pos is display-only: the sync plan doesn't change because of it
    assert env.post("/api/sync/preview").status_code == 200


def test_graph_bands(env: Env):
    env.approve_and_import()
    g = env.get("/api/graph").json()
    assert g["bands"] == {}
    r = env.put("/api/graph", json={"version": g["version"], "nodes": g["nodes"], "bands": {"1": {"top": 30.4, "left": 80}}})
    assert r.status_code == 200
    assert r.json()["bands"] == {"1": {"top": 30, "bottom": 0, "left": 80, "right": 0}}
    # leaving bands out keeps them
    r2 = env.put("/api/graph", json={"version": r.json()["version"], "nodes": r.json()["nodes"]})
    assert r2.json()["bands"]["1"]["top"] == 30
    bad = env.put("/api/graph", json={"version": r2.json()["version"], "nodes": g["nodes"], "bands": {"1": {"top": -1}}})
    assert bad.status_code == 422


def test_one_click_quit_sync_reopen(env):
    """Quit (fake) rekordbox, then the preview can commit, then reopen what was closed."""
    from rkb_organizer.safety.control import RekordboxControl

    calls = []

    def run(cmd, **kw):
        calls.append(cmd[0])
        env.running = cmd[0] == "open"
        import subprocess
        return subprocess.CompletedProcess(cmd, 0, "", "")

    env.state.control = RekordboxControl(run=run, apps=lambda: ["/Applications/rekordbox 6/rekordbox.app"],
                                         busy=lambda: env.running, sleep=lambda s: None)
    env.approve_and_import()
    env.running = True
    pv = env.post("/api/sync/preview").json()
    assert pv["busy"] and not pv["can_commit"]
    r = env.post("/api/rekordbox/quit")
    assert r.status_code == 200 and r.json()["closed"] == ["/Applications/rekordbox 6/rekordbox.app"]
    assert env.get("/api/status").json()["closed_by_app"] == ["/Applications/rekordbox 6/rekordbox.app"]
    pv = env.post("/api/sync/preview").json()
    assert pv["can_commit"]
    assert env.post(f"/api/sync/commit/{pv['plan_id']}").json()["result"] == "OK"
    r = env.post("/api/rekordbox/reopen")
    assert r.json()["opened"] == ["/Applications/rekordbox 6/rekordbox.app"] and env.running
    assert calls == ["osascript", "open"]
    assert env.get("/api/status").json()["closed_by_app"] == []


def test_quit_failure_is_a_409_with_the_reason(env):
    from rkb_organizer.safety.control import RekordboxControl
    import subprocess

    env.running = True
    env.state.control = RekordboxControl(
        run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "(-1743)"),
        apps=lambda: ["/Applications/rekordbox 6/rekordbox.app"], busy=lambda: env.running, sleep=lambda s: None)
    r = env.post("/api/rekordbox/quit")
    assert r.status_code == 409 and "Automation" in r.json()["detail"]["error"]


def test_settings_endpoint_and_comment_preview(env: Env):
    """R-SYNC-11: the setting is stored, clears old previews, and shows up in the plan."""
    env.approve_and_import()
    pv = env.post("/api/sync/preview").json()
    assert env.post(f"/api/sync/commit/{pv['plan_id']}").status_code == 200
    assert env.get("/api/settings").json() == {"genre_comments": False, "genre_playlists": False,
                                               "playlist_folders": {}}
    old = env.post("/api/sync/preview").json()
    assert old["comments"] == [] and old["noop"]
    assert env.client.put("/api/settings", json={"genre_comments": True}).status_code == 403
    assert env.put("/api/settings", json={"genre_comments": True}).json()["genre_comments"] is True
    assert env.post(f"/api/sync/commit/{old['plan_id']}").status_code == 404  # preview cleared
    pv = env.post("/api/sync/preview").json()
    assert pv["summary"]["comments_changed"] == len(pv["comments"]) > 0
    c = pv["comments"][0]
    assert set(c) == {"track", "title", "old", "new"} and c["new"] != c["old"]
    assert env.post(f"/api/sync/commit/{pv['plan_id']}").json()["result"] == "OK"
    assert env.post("/api/sync/preview").json()["noop"]
