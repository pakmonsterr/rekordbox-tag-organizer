"""Command-line entry point (`uv run rkb ...`). Subcommands are added per phase."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rkb", description="rekordbox genre organizer")
    parser.add_argument("--version", action="version", version=f"rkb-organizer {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("check-processes", help="list running rekordbox processes (exit 1 if any)")

    cp = sub.add_parser("compat", help="compatibility check against the approved baseline")
    cp.add_argument("--approve", action="store_true", help="approve the current fingerprint")

    pr = sub.add_parser("probe", help="P2.4 live write round-trip (ZZ Test / ZZ Probe)")
    psub = pr.add_subparsers(dest="probe_cmd", required=True)
    t = psub.add_parser("tracks", help="search tracks by title")
    t.add_argument("query")
    w = psub.add_parser("write", help="back up, then create ZZ Test/ZZ Probe linked to TRACK_ID")
    w.add_argument("track_id")
    w.add_argument("--yes", action="store_true", help="actually write (otherwise dry run)")
    psub.add_parser("verify", help="show whether the probe rows are present")
    c = psub.add_parser("cleanup", help="back up, then soft-delete the probe rows")
    c.add_argument("--yes", action="store_true")
    r = psub.add_parser("restore", help="restore the backup taken before 'probe write'")
    r.add_argument("--yes", action="store_true")
    dp = sub.add_parser("plan-draft", help="read-only: propose a taxonomy from 'Genre' and print the first sync plan")
    dp.add_argument("--db", type=Path, help="a library COPY to read instead of the live library (via temp copy)")
    im = sub.add_parser("import", help="propose a taxonomy from the 'Genre' group and save genres.yaml")
    im.add_argument("--yes", action="store_true", help="actually save (otherwise just show)")
    sy = sub.add_parser("sync", help="preview (default) or commit a sync")
    sy.add_argument("--commit", action="store_true", help="write to the library after previewing")
    sy.add_argument("--yes", action="store_true", help="required with --commit")
    sy.add_argument("--delete-source-group", action="store_true", help="delete the emptied 'Genre' group (R-IMP-5)")
    sy.add_argument("--name", action="append", default=[], metavar="NODE=app|rekordbox",
                    help="resolve a rename conflict")
    sy.add_argument("--on-delete", action="append", default=[], metavar="NODE=reassign|remove",
                    help="resolve a deleted-genre conflict")
    sy.add_argument("--details", action="store_true", help="list every link change")
    sv = sub.add_parser("serve", help="run the local web API (127.0.0.1 only)")
    sv.add_argument("--port", type=int, default=None)
    sv.add_argument("--host", default="127.0.0.1")
    return parser


def _pairs(items: list[str], allowed: set[str]) -> dict[str, str]:
    out = {}
    for item in items:
        k, _, v = item.partition("=")
        if v not in allowed:
            raise SystemExit(f"bad value {item!r}; expected NODE={'|'.join(sorted(allowed))}")
        out[k] = v
    return out


def cmd_import(args) -> int:
    from . import sync
    from .config import load_paths

    paths = load_paths()
    graph, src = sync.propose_import(paths)
    if src is None:
        print("no 'Genre' group found")
        return 1
    for root in ("edm", "non-edm"):
        kids = sorted(graph.nodes[k].name for k in graph.children(root))
        print(f"{graph.nodes[root].name}: {', '.join(kids)}")
    if not args.yes:
        print(f"\ndry run: would save {paths.graph_file}. Re-run with --yes.")
        return 0
    try:
        print(f"saved {sync.save_import(paths, graph)}")
    except sync.SyncAborted as exc:
        print(f"refused: {exc}")
        return 2
    return 0


def print_preview(pv, details: bool = False) -> None:
    plan, graph, state = pv.plan, pv.graph, pv.state
    name = lambda k: graph.nodes[k].name if k in graph.nodes else k  # noqa: E731
    title = lambda t: (state.tracks[t].title if t in state.tracks else t) or t  # noqa: E731
    print("Plan:")
    for k, v in plan.summary().items():
        print(f"  {k:<16} {v}")
    for op in plan.create_groups:
        print(f"  + group {op.name}")
    for op in plan.create_tags:
        print(f"  + tag {op.name} (L{op.level})")
    for op in plan.renames:
        print(f"  ~ rename '{op.old}' -> '{op.new}'")
    for op in plan.moves:
        print(f"  > move {name(op.node)} to L{op.level}")
    for op in plan.delete_tags:
        print(f"  - tag {op.name}")
    for op in plan.delete_groups:
        print(f"  - group {op.name}")
    if details:
        for op in plan.link_adds:
            print(f"  + {title(op.track)}: {name(op.node)}")
        for op in plan.link_removes:
            print(f"  - {title(op.track)}: {name(op.node)}")
    if plan.offer_delete_group and not plan.delete_groups:
        print(f"  offer: delete emptied group '{plan.offer_delete_group.name}' (--delete-source-group)")
    for r in plan.implied_readds:
        print(f"  note: {title(r.track)}: {name(r.node)} will be re-added (implied by "
              f"{', '.join(name(x) for x in r.implied_by)})")
    for u in plan.unknown_tags:
        print(f"  unknown genre: '{u.name}' in L{u.level} ({u.tracks} tracks), left alone")
    for c in plan.conflicts:
        print(f"  CONFLICT: {c}")
    for w in plan.warnings:
        print(f"  warning: {w}")
    print(f"compat: {'WRITABLE' if pv.compat.writable else 'READ-ONLY'} ({pv.compat.reason})")
    print(f"rekordbox: {'RUNNING' if pv.busy else 'not running'}")
    print(f"token: {pv.token}")


def cmd_sync(args) -> int:
    from . import sync
    from .config import load_paths

    paths = load_paths()
    opts = sync.SyncOptions(
        name_choices=_pairs(args.name, {"app", "rekordbox"}),
        delete_choices=_pairs(args.on_delete, {"reassign", "remove"}),
        delete_source_group=args.delete_source_group,
    )
    try:
        pv = sync.preview(paths, opts)
        print_preview(pv, args.details)
        if not args.commit:
            return 0
        if not args.yes:
            print("\ndry run: add --yes to write.")
            return 0
        res = sync.commit(paths, pv.token, opts)
    except sync.SyncError as exc:
        print(f"\n{type(exc).__name__}: {exc}")
        return 2
    print(f"\n{res.result}" + (f"; backup {res.backup}" if res.backup else ""))
    return 0


def cmd_plan_draft(args) -> int:
    from .config import load_paths
    from .domain.importer import propose_graph
    from .domain.planner import compute_plan
    from .domain.snapshot import TaxonomySnapshot
    from .rb.adapter import read_live_state
    from .rb.library import resolve_library_key

    lib_dir = args.db.parent if args.db else load_paths().library_dir
    key = resolve_library_key(lib_dir)
    state = read_live_state(lib_dir, key)
    graph, source = propose_graph(state)
    if source is None:
        print("no 'Genre' group found")
        return 1
    plan = compute_plan(graph, state, TaxonomySnapshot(), source_group_id=source)

    print(f"library: {lib_dir}  (read-only, via a temp copy)\n")
    print("Proposed taxonomy (R-IMP-1a):")
    leaf_count: dict[str, int] = {}
    closure_count: dict[str, int] = {}
    for e in plan.tracks.values():
        for n in e.leaves:
            leaf_count[n] = leaf_count.get(n, 0) + 1
        for n in e.applied:
            closure_count[n] = closure_count.get(n, 0) + 1
    for root in ("edm", "non-edm"):
        r = graph.nodes[root]
        print(f"  L0 {r.name:<26} tracks in closure: {closure_count.get(root, 0)}")
        kids = sorted(graph.children(root), key=lambda k: graph.nodes[k].name.casefold())
        for k in kids:
            n = graph.nodes[k]
            tag = state.tags[n.rb_tag_id]
            renamed = f"  (was '{tag.name}')" if tag.name != n.name else ""
            print(f"    L1 {n.name:<24} leaf on {leaf_count.get(k, 0):>3} tracks{renamed}")
    excluded = [t.name for t in state.tags_in_group(source) if t.id not in plan.owned_ids]
    print(f"  not imported (stay in 'Genre'): {', '.join(excluded) or '-'}\n")

    print("First sync would do:")
    for k, v in plan.summary().items():
        if v:
            print(f"  {k:<16} {v}")
    print(f"  tracks tagged    {len(plan.tracks)} of {len(state.tracks)}")
    if plan.offer_delete_group:
        print("  offer: delete the emptied 'Genre' group (unticked)")
    else:
        print("  'Genre' group kept (it still holds non-imported tags)")
    by_node: dict[str, int] = {}
    for a in plan.link_adds:
        by_node[a.node] = by_node.get(a.node, 0) + 1
    for k, c in sorted(by_node.items()):
        print(f"  + {graph.nodes[k].name}: added to {c} tracks")
    for c in plan.conflicts:
        print(f"  CONFLICT: {c}")
    for u in plan.unknown_tags:
        print(f"  unknown genre: {u.name}")
    for wmsg in plan.warnings:
        print(f"  warning: {wmsg}")
    multi = [e for e in plan.tracks.values() if len(e.leaves) > 1]
    print(f"\nTracks with more than one leaf genre: {len(multi)}")
    return 0


def cmd_compat(args) -> int:
    from .config import load_paths
    from .safety import compat

    paths = load_paths()
    st = compat.check(paths.library_dir, paths.compat_baseline)
    fp = st.fingerprint
    for app, ver in fp.app_versions.items():
        print(f"{app:11} {ver or 'not installed'}")
    print(f"pyrekordbox {fp.pyrekordbox_version}")
    print(f"decrypts    {fp.decrypt_ok} (key: {fp.key_source})")
    print(f"schema      {(fp.schema_hash or '-')[:16]}…")
    print(f"status      {'WRITABLE' if st.writable else 'READ-ONLY'}: {st.reason}")
    if args.approve:
        compat.approve(fp, paths.compat_baseline)
        print(f"approved -> {paths.compat_baseline}")
        return 0
    return 0 if st.writable else 1


def cmd_probe(args) -> int:
    from . import probe
    from .config import load_paths

    paths = load_paths()
    print(f"library: {paths.library_dir}\ndata:    {paths.data_dir}")
    try:
        if args.probe_cmd == "tracks":
            for tr in probe.find_tracks(paths, args.query):
                print(f"  {tr.id:>12}  {tr.title}")
            return 0
        if args.probe_cmd == "verify":
            rec = probe.load_record(paths)
            print(f"probe: {rec}")
            for k, v in probe.verify(paths).items():
                print(f"  {k}: {v}")
            return 0
        if not args.yes:
            print(f"dry run: would run 'probe {args.probe_cmd}'. Re-run with --yes to write.")
            return 0
        if args.probe_cmd == "write":
            rec = probe.write(paths, args.track_id)
            print(f"written: group={rec.group_id} tag={rec.tag_id} track='{rec.track_title}'")
            print(f"backup:  {rec.backup_before_write}")
        elif args.probe_cmd == "cleanup":
            rec = probe.cleanup(paths)
            print(f"cleaned up; backup: {rec.backup_before_cleanup}")
        elif args.probe_cmd == "restore":
            pre = probe.restore(paths)
            print(f"restored pre-write backup; previous files kept in {pre}")
        return 0
    except probe.ProbeError as exc:
        print(f"refused: {exc}")
        return 2


def cmd_check_processes() -> int:
    from .safety.process import find_rekordbox_processes

    procs = find_rekordbox_processes()
    if not procs:
        print("rekordbox: NOT running (library is free)")
        return 0
    print(f"rekordbox: RUNNING ({len(procs)} process(es)); library is busy")
    for p in procs:
        print(f"  {p.kind:9} pid={p.pid:<6} {p.name}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "check-processes":
        return cmd_check_processes()
    if args.command == "probe":
        return cmd_probe(args)
    if args.command == "compat":
        return cmd_compat(args)
    if args.command == "serve":
        from .server import DEFAULT_PORT, NotLoopback, run

        try:
            run(args.host, args.port or DEFAULT_PORT)
        except NotLoopback as exc:
            print(f"refused: {exc}")
            return 2
        return 0
    if args.command == "import":
        return cmd_import(args)
    if args.command == "sync":
        return cmd_sync(args)
    if args.command == "plan-draft":
        return cmd_plan_draft(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
