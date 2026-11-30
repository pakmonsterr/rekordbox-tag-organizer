"""Command-line entry point (`uv run rkb ...`). Subcommands are added per phase."""

from __future__ import annotations

import argparse
import sys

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
    return parser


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
    return 0


if __name__ == "__main__":
    sys.exit(main())
