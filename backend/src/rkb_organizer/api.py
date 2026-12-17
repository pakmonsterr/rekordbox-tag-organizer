"""HTTP API (P5; design §8, R-LAUNCH-3, NFR-2).

Local-only hardening, since any web page the owner visits can try to reach
127.0.0.1:
- The Host header must be a loopback name (blocks DNS rebinding).
- State-changing requests (POST/PUT) must carry `X-RKB: 1`. Browsers can't
  send a custom header cross-origin without a CORS preflight, and we never
  answer preflights, so other sites can't trigger writes.
- No CORS headers at all.

Ownership: the client can never set `rb_tag_id` or `managed_groups` via
PUT /api/graph. Those only come from sync, import or adopting an unknown tag,
so the UI can't make a foreign tag "managed" by accident.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, sync
from .config import PIONEER_DIR, Paths, is_inside, load_settings, save_settings
from .domain.graph import Graph, GraphError, Node
from .domain.graph_io import GraphFile, GraphFileError
from .domain.importer import propose_graph
from .domain.snapshot import read_log
from .rb.adapter import read_live_state
from .safety.control import ControlError, RekordboxControl
from .rb.library import resolve_library_key
from .safety import compat
from .safety.process import find_rekordbox_processes, library_busy

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
IDLE_TIMEOUT_S = 2 * 60 * 60


# --- request/response models ---------------------------------------------------

class NodeIn(BaseModel):
    key: str
    name: str
    level: int
    parents: list[str] = Field(default_factory=list)
    color: str | None = None
    pos: list[float] | None = None  # UI-only bubble centre [x, y]
    pin: bool = False  # UI-only: placed by hand


class GraphIn(BaseModel):
    version: str | None = None          # from GET; mismatch → 409
    group_prefix: str | None = None
    nodes: list[NodeIn]
    # UI-only extra room per level band: {"1": {"top": 40, "right": 120}}; omitted = keep as is
    bands: dict[int, dict[str, float]] | None = None


class ImportNodeIn(NodeIn):
    rb_tag_id: str | None = None


class ImportIn(BaseModel):
    nodes: list[ImportNodeIn]
    group_prefix: str = "Genre L"
    source_group_id: str | None = None
    overwrite: bool = False


class AdoptIn(BaseModel):
    tag_id: str
    key: str | None = None
    parents: list[str] = Field(default_factory=list)


class SyncOptionsIn(BaseModel):
    name_choices: dict[str, Literal["app", "rekordbox"]] = Field(default_factory=dict)
    delete_choices: dict[str, Literal["reassign", "remove"]] = Field(default_factory=dict)
    delete_source_group: bool = False


class ChoicesIn(BaseModel):
    name_choices: dict[str, Literal["app", "rekordbox"]] = Field(default_factory=dict)
    delete_choices: dict[str, Literal["reassign", "remove"]] = Field(default_factory=dict)


class SettingsIn(BaseModel):
    genre_comments: bool | None = None
    genre_playlists: bool | None = None
    playlist_folders: dict[str, str] | None = None   # top genre key -> folder ID ("" = new)


class RestoreIn(BaseModel):
    confirm: bool = False


# --- app state -----------------------------------------------------------------

UI_DIR = Path(os.environ.get("RKB_UI_DIR") or Path(__file__).resolve().parents[3] / "frontend" / "dist")


def default_busy(paths: Paths) -> Callable[[], bool]:
    """rekordbox only ever holds the real library; a copy elsewhere is never busy."""
    return library_busy if is_inside(paths.library_dir, PIONEER_DIR) else (lambda: False)


@dataclass
class AppState:
    paths: Paths
    busy: Callable[[], bool] | None = None
    apps: dict[str, Path] = field(default_factory=lambda: dict(compat.APPS))
    idle_timeout: float = IDLE_TIMEOUT_S
    idle_check: float = 60.0
    on_shutdown: Callable[[], None] = lambda: None
    last_seen: float = field(default_factory=time.monotonic)
    previews: dict[str, sync.SyncOptions] = field(default_factory=dict)
    shutting_down: bool = False
    control: RekordboxControl | None = None

    def __post_init__(self) -> None:
        if self.busy is None:
            self.busy = default_busy(self.paths)
        if self.control is None:
            self.control = RekordboxControl(busy=self.busy)

    @property
    def choices_file(self) -> Path:
        return self.paths.data_dir / "choices.json"

    def load_choices(self) -> dict:
        try:
            return json.loads(self.choices_file.read_text())
        except (OSError, ValueError):
            return {"name_choices": {}, "delete_choices": {}}

    def save_choices(self, d: dict) -> None:
        from .domain.graph_io import atomic_write_text

        atomic_write_text(self.choices_file, json.dumps(d, indent=1))

    def touch(self) -> None:
        self.last_seen = time.monotonic()

    def shutdown(self) -> None:
        if not self.shutting_down:
            self.shutting_down = True
            self.on_shutdown()


def _host_name(host: str) -> str:
    """'127.0.0.1:8000' -> '127.0.0.1', '[::1]:8000' -> '[::1]'."""
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.rsplit(":", 1)[0]


def _file_version(paths: Paths) -> str | None:
    p = paths.graph_file
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16] if p.is_file() else None


def _pos(p: list[float] | None) -> tuple[int, int] | None:
    if p is None:
        return None
    if len(p) != 2:
        raise HTTPException(422, {"error": "invalid graph", "problems": [{"node": None, "message": "pos must be [x, y]"}]})
    return (round(p[0]), round(p[1]))


def graph_json(g: Graph, version: str | None) -> dict:
    return {
        "version": version,
        "group_prefix": g.group_prefix,
        "managed_groups": {str(k): v for k, v in sorted(g.managed_groups.items())},
        "bands": {str(k): dict(zip(("top", "bottom", "left", "right"), v)) for k, v in sorted(g.bands.items())},
        "nodes": [{"key": n.key, "name": n.name, "level": n.level, "parents": list(n.parents),
                   "rb_tag_id": n.rb_tag_id, "color": n.color, "pos": list(n.pos) if n.pos else None, "pin": n.pin} for n in g.nodes.values()],
    }


def _graph_error(e: GraphError | GraphFileError) -> HTTPException:
    probs = [{"node": k, "message": m} for k, m in e.problems] if isinstance(e, GraphError) else \
            [{"line": ln, "message": m} for ln, m in e.problems]
    return HTTPException(422, {"error": "invalid graph", "problems": probs})


def _rule_text(conditions) -> str | None:
    if conditions is None:
        return None
    from .rb.models import OP_CONTAINS
    return " and ".join(f"Comments {'contains' if op == OP_CONTAINS else 'does not contain'} {v}"
                        for op, v in conditions)


def _plan_json(pv: sync.Preview) -> dict:
    plan, g, s = pv.plan, pv.graph, pv.state
    name = lambda k: g.nodes[k].name if k in g.nodes else k  # noqa: E731
    title = lambda t: (s.tracks[t].title if t in s.tracks else None) or t  # noqa: E731
    tracks: dict[str, dict] = {}
    for op in plan.link_adds:
        tracks.setdefault(op.track, {"track": op.track, "title": title(op.track),
                                     "add": [], "remove": []})["add"].append(name(op.node))
    for op in plan.link_removes:
        tracks.setdefault(op.track, {"track": op.track, "title": title(op.track),
                                     "add": [], "remove": []})["remove"].append(name(op.node))
    comments = [{"track": c.track, "title": title(c.track), "old": c.old, "new": c.new}
                for c in plan.comments]
    return {
        "plan_id": pv.token,
        "summary": plan.summary(),
        "noop": plan.is_noop,
        "can_commit": pv.can_commit,
        "busy": pv.busy,
        "writable": pv.compat.writable,
        "read_only_reason": None if pv.compat.writable else pv.compat.reason,
        "tag_ops": [
            *({"op": "create_group", "name": o.name} for o in plan.create_groups),
            *({"op": "create_tag", "node": o.node, "name": o.name, "level": o.level} for o in plan.create_tags),
            *({"op": "rename", "node": o.node, "old": o.old, "new": o.new} for o in plan.renames),
            *({"op": "move", "node": o.node, "name": name(o.node), "level": o.level} for o in plan.moves),
            *({"op": "delete_tag", "node": o.node, "name": o.name} for o in plan.delete_tags),
            *({"op": "delete_group", "name": o.name} for o in plan.delete_groups),
        ],
        "reorders": len(plan.reorders),
        "graph_renames": plan.graph_renames,
        "tracks": sorted(tracks.values(), key=lambda t: (t["title"] or "").casefold()),
        "comments": sorted(comments, key=lambda t: (t["title"] or "").casefold()),
        "playlists": [
            *({"op": "create", "where": o.where, "name": o.name,
               "kind": "folder" if o.conditions is None else "smart",
               "rule": _rule_text(o.conditions)} for o in plan.create_playlists),
            *({"op": "update", "where": o.where, "name": o.name or o.old_name, "old": o.old_name,
               "what": [k for k in ("name", "parent", "seq", "conditions") if getattr(o, k) is not None],
               "rule": _rule_text(o.conditions)} for o in plan.update_playlists),
            *({"op": "delete", "name": o.name, "kind": "folder" if o.folder else "smart"}
              for o in plan.delete_playlists),
        ],
        "conflicts": [
            {"type": "name", "node": c.node, "app_name": c.app_name, "rb_name": c.rb_name}
            if hasattr(c, "rb_name") else
            {"type": "deleted_leaf", "node": c.node, "name": c.name, "tracks": c.tracks}
            for c in plan.conflicts],
        "implied_readds": [{"track": r.track, "title": title(r.track), "node": name(r.node),
                            "implied_by": [name(x) for x in r.implied_by]} for r in plan.implied_readds],
        "unknown_tags": [{"tag_id": u.tag_id, "name": u.name, "level": u.level, "tracks": u.tracks}
                         for u in plan.unknown_tags],
        "offer_delete_group": ({"group_id": plan.offer_delete_group.group_id,
                                "name": plan.offer_delete_group.name}
                               if plan.offer_delete_group else None),
        "warnings": plan.warnings,
    }


# --- app factory -----------------------------------------------------------------

def create_app(st: AppState) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(_idle_watch(st))
        yield
        task.cancel()

    app = FastAPI(title="rkb-organizer", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.rkb = st

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if _host_name(request.headers.get("host") or "") not in LOOPBACK_HOSTS:
            return JSONResponse({"error": "forbidden host"}, status_code=403)
        if request.url.path.startswith("/api/"):
            if request.method not in ("GET", "HEAD") and request.headers.get("x-rkb") != "1":
                return JSONResponse({"error": "missing X-RKB header"}, status_code=403)
            st.touch()
        return await call_next(request)

    # -- lifecycle -------------------------------------------------------------
    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    @app.post("/api/quit")
    async def quit_():
        asyncio.get_running_loop().call_later(0.2, st.shutdown)
        return {"ok": True}

    # -- status / compat ---------------------------------------------------------
    @app.get("/api/status")
    def status():
        cs = compat.check(st.paths.library_dir, st.paths.compat_baseline, st.apps)
        procs = find_rekordbox_processes() if st.busy is library_busy else []
        return {
            "writable": cs.writable,
            "reason": cs.reason,
            "differences": cs.differences,
            "fingerprint": cs.fingerprint.comparable(),
            "baseline": cs.baseline.comparable() if cs.baseline else None,
            "rekordbox_running": st.busy(),
            "closed_by_app": list(st.control.closed),
            "processes": [{"pid": p.pid, "name": p.name, "kind": p.kind} for p in procs],
            "graph_exists": st.paths.graph_file.is_file(),
            "paths": {"library": str(st.paths.library_dir), "data": str(st.paths.data_dir),
                      "graph": str(st.paths.graph_file)},
        }

    @app.post("/api/compat/approve")
    def approve():
        fp = compat.take_fingerprint(st.paths.library_dir, st.apps)
        try:
            compat.approve(fp, st.paths.compat_baseline)
        except ValueError as e:
            raise HTTPException(409, {"error": str(e)})
        return {"ok": True, "fingerprint": fp.comparable()}

    # -- graph -------------------------------------------------------------------
    def _load() -> GraphFile:
        try:
            return sync.load_graph_file(st.paths)
        except sync.SyncAborted as e:
            raise HTTPException(404, {"error": str(e)})
        except GraphFileError as e:
            raise _graph_error(e)

    @app.get("/api/graph")
    def get_graph(counts: bool = False):
        gf = _load()
        out = graph_json(gf.graph, _file_version(st.paths))
        if counts:  # R-GRAPH-8, as of this read
            pv = sync.preview(st.paths, busy=st.busy, apps=st.apps)
            leaf: dict[str, int] = {}
            clo: dict[str, int] = {}
            for e in pv.plan.tracks.values():
                for k in e.leaves:
                    leaf[k] = leaf.get(k, 0) + 1
                for k in e.applied:
                    clo[k] = clo.get(k, 0) + 1
            out["counts"] = {k: {"leaf": leaf.get(k, 0), "closure": clo.get(k, 0)} for k in gf.graph.nodes}
        return out

    @app.put("/api/graph")
    def put_graph(body: GraphIn):
        gf = _load()
        cur = _file_version(st.paths)
        if body.version is not None and body.version != cur:
            raise HTTPException(409, {"error": "genres.yaml changed since you loaded it", "version": cur})
        old = gf.graph
        nodes = {}
        for n in body.nodes:
            if n.key in nodes:
                raise HTTPException(422, {"error": "invalid graph",
                                          "problems": [{"node": n.key, "message": f"key '{n.key}' listed twice"}]})
            keep = old.nodes[n.key].rb_tag_id if n.key in old.nodes else None
            nodes[n.key] = Node(n.key, n.name.strip(), n.level, tuple(n.parents), keep,
                                n.color.lower() if n.color else None,
                                _pos(n.pos), n.pin)
        bands = dict(old.bands)
        if body.bands is not None:
            bands = {}
            for lvl, sp in body.bands.items():
                if set(sp) - {"top", "bottom", "left", "right"} or any(v < 0 for v in sp.values()):
                    raise HTTPException(422, {"error": "invalid graph", "problems": [
                        {"node": None, "message": f"bands: level {lvl} needs top/bottom/left/right ≥ 0"}]})
                v = tuple(round(sp.get(s, 0)) for s in ("top", "bottom", "left", "right"))
                if any(v):
                    bands[lvl] = v
        new = Graph(nodes, body.group_prefix or old.group_prefix, dict(old.managed_groups),
                    old.schema_version, bands)
        try:
            new.validate()
        except GraphError as e:
            raise _graph_error(e)
        gf.graph = new
        gf.save()
        return graph_json(new, _file_version(st.paths))

    @app.post("/api/graph/adopt")
    def adopt(body: AdoptIn):
        """R-SYNC-9: take an unknown tag from a managed group into the graph."""
        gf = _load()
        key = resolve_library_key(st.paths.library_dir)
        state = read_live_state(st.paths.library_dir, key)
        level_of = {gid: lvl for lvl, gid in gf.graph.managed_groups.items()}
        tag = state.tags.get(body.tag_id)
        if tag is None or tag.group_id not in level_of or body.tag_id in gf.graph.by_rb_tag_id():
            raise HTTPException(409, {"error": "not an unknown tag in a managed group"})
        try:
            k = gf.graph.add_node(tag.name, level_of[tag.group_id], body.parents,
                                  key=body.key, rb_tag_id=tag.id)
        except GraphError as e:
            raise _graph_error(e)
        gf.save()
        return {"key": k, **graph_json(gf.graph, _file_version(st.paths))}

    # -- library -----------------------------------------------------------------
    @app.get("/api/library/tags")
    def library_tags():
        key = resolve_library_key(st.paths.library_dir)
        state = read_live_state(st.paths.library_dir, key)
        g = GraphFile.load(st.paths.graph_file).graph if st.paths.graph_file.is_file() else Graph()
        managed_tags = g.by_rb_tag_id()
        managed_groups = {gid: lvl for lvl, gid in g.managed_groups.items()}
        counts: dict[str, int] = {}
        for ids in state.links.values():
            for t in ids:
                counts[t] = counts.get(t, 0) + 1
        groups = []
        for grp in sorted(state.groups.values(), key=lambda x: (x.seq or 0, x.name)):
            in_managed = grp.id in managed_groups
            groups.append({
                "id": grp.id, "name": grp.name, "managed": in_managed,
                "level": managed_groups.get(grp.id),
                "tags": [{
                    "id": t.id, "name": t.name, "tracks": counts.get(t.id, 0),
                    "class": "managed" if t.id in managed_tags else ("unknown" if in_managed else "foreign"),
                    "node": managed_tags.get(t.id),
                } for t in state.tags_in_group(grp.id)],
            })
        return {"groups": groups, "tracks_total": len(state.tracks),
                "tracks_tagged": len(state.links)}

    # -- import ------------------------------------------------------------------
    @app.get("/api/import/proposal")
    def import_proposal():
        key = resolve_library_key(st.paths.library_dir)
        state = read_live_state(st.paths.library_dir, key)
        g, src = propose_graph(state)
        return {"source_group_id": src, "graph_exists": st.paths.graph_file.is_file(),
                **graph_json(g, None)}

    @app.post("/api/import")
    def do_import(body: ImportIn):
        if st.paths.graph_file.is_file() and not body.overwrite:
            raise HTTPException(409, {"error": "genres.yaml already exists"})
        key = resolve_library_key(st.paths.library_dir)
        state = read_live_state(st.paths.library_dir, key)
        nodes = {}
        for n in body.nodes:
            if n.rb_tag_id is not None and n.rb_tag_id not in state.tags:
                raise HTTPException(422, {"error": f"tag {n.rb_tag_id} does not exist"})
            nodes[n.key] = Node(n.key, n.name.strip(), n.level, tuple(n.parents), n.rb_tag_id,
                                n.color.lower() if n.color else None,
                                _pos(n.pos), n.pin)
        g = Graph(nodes, body.group_prefix)
        try:
            sync.save_import(st.paths, g, overwrite=body.overwrite)
        except GraphError as e:
            raise _graph_error(e)
        return graph_json(g, _file_version(st.paths))

    # -- sync --------------------------------------------------------------------
    def _opts(body: SyncOptionsIn | None) -> sync.SyncOptions:
        """Stored choices (OQ-05/07, set via /api/sync/choices) + this request's."""
        b = body or SyncOptionsIn()
        saved = st.load_choices()
        return sync.SyncOptions({**saved.get("name_choices", {}), **b.name_choices},
                                {**saved.get("delete_choices", {}), **b.delete_choices},
                                delete_source_group=b.delete_source_group)

    @app.get("/api/sync/choices")
    def get_choices():
        return st.load_choices()

    @app.put("/api/sync/choices")
    def put_choices(body: ChoicesIn):
        d = {"name_choices": dict(body.name_choices), "delete_choices": dict(body.delete_choices)}
        st.save_choices(d)
        return d

    # Owner settings. genre_comments (R-SYNC-11) takes effect at the next sync.
    @app.get("/api/settings")
    def get_settings():
        return load_settings(st.paths)

    @app.put("/api/settings")
    def put_settings(body: SettingsIn):
        st.previews.clear()   # a preview made with the old setting can't be committed
        return save_settings(st.paths, body.model_dump(exclude_none=True))

    # R-SYNC-12: which playlist folders each top genre can go into.
    @app.get("/api/playlist-folders")
    def playlist_folders():
        try:
            return sync.playlist_folder_choices(st.paths)
        except sync.SyncAborted as e:
            raise HTTPException(409, {"error": str(e)})

    @app.post("/api/sync/preview")
    def preview(body: SyncOptionsIn | None = None):
        opts = _opts(body)
        try:
            pv = sync.preview(st.paths, opts, busy=st.busy, apps=st.apps)
        except sync.SyncAborted as e:
            raise HTTPException(409, {"error": str(e)})
        st.previews[pv.token] = opts
        return _plan_json(pv)

    @app.post("/api/sync/commit/{plan_id}")
    def commit(plan_id: str):
        opts = st.previews.get(plan_id)
        if opts is None:
            raise HTTPException(404, {"error": "unknown plan; preview again"})
        try:
            res = sync.commit(st.paths, plan_id, opts, busy=st.busy, apps=st.apps)
        except sync.SyncAborted as e:
            raise HTTPException(409, {"error": str(e)})
        except sync.SyncFailed as e:
            raise HTTPException(500, {"error": f"sync failed and the backup was restored: {e}"})
        st.previews.clear()
        if res.result == "OK":
            st.choices_file.unlink(missing_ok=True)  # choices are consumed by the sync
        return {"result": res.result, "backup": str(res.backup) if res.backup else None,
                "summary": res.plan.summary()}

    # One-click sync (research §8): quit rekordbox gracefully, sync, reopen it.
    @app.post("/api/rekordbox/quit")
    def rekordbox_quit():
        try:
            closed = st.control.quit()
        except ControlError as e:
            raise HTTPException(409, {"error": str(e)})
        return {"closed": closed, "closed_by_app": list(st.control.closed)}

    @app.post("/api/rekordbox/reopen")
    def rekordbox_reopen():
        try:
            return {"opened": st.control.reopen()}
        except ControlError as e:
            raise HTTPException(500, {"error": str(e)})

    @app.get("/api/sync/log")
    def sync_log():
        entries = read_log(st.paths.sync_log)
        out = []
        for i, e in enumerate(entries):
            b = e.get("backup")
            out.append({"id": i, **e,
                        "restorable": bool(b) and e.get("result") == "OK" and Path(b, "manifest.json").is_file()})
        return {"entries": list(reversed(out))}

    @app.post("/api/restore/{log_id}")
    def restore(log_id: int, body: RestoreIn):
        if not body.confirm:
            raise HTTPException(400, {"error": "set confirm: true"})
        entries = read_log(st.paths.sync_log)
        if not 0 <= log_id < len(entries) or not entries[log_id].get("backup"):
            raise HTTPException(404, {"error": "no backup for that log entry"})
        try:
            pre = sync.restore_sync_backup(st.paths, Path(entries[log_id]["backup"]), busy=st.busy)
        except sync.SyncAborted as e:
            raise HTTPException(409, {"error": str(e)})
        st.previews.clear()
        return {"ok": True, "pre_restore": str(pre)}

    @app.get("/api/{rest:path}")
    def api_404(rest: str):
        raise HTTPException(404, {"error": "no such endpoint"})

    if (UI_DIR / "index.html").is_file():
        app.mount("/", StaticFiles(directory=UI_DIR, html=True), name="ui")
    else:
        @app.get("/")
        def no_ui():
            return JSONResponse({"error": f"UI not built; run 'npm run build' in frontend/ ({UI_DIR})"},
                                status_code=503)

    return app


async def _idle_watch(st: AppState) -> None:
    while not st.shutting_down:
        await asyncio.sleep(st.idle_check)
        if time.monotonic() - st.last_seen > st.idle_timeout:
            st.shutdown()
            return


__all__ = ["AppState", "create_app"]
