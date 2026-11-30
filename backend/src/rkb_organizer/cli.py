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
    return parser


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
    return 0


if __name__ == "__main__":
    sys.exit(main())
