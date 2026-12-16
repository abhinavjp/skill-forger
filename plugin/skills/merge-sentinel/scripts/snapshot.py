"""Take a complete evidence snapshot once, then read only what a question needs.

    take    --mr GROUP/PROJECT!IID [--host H] [--token-env NAME | --glab] --out DIR
    take    --local --base REF [--head REF] [--repo PATH] --out DIR
    index   DIR                      reprint the map
    diff    DIR [PATH|F# ...]        no names: every reviewable diff
    threads DIR [T# ...]             no names: every human discussion
    file    DIR PATH [--ref head|base]
    search  DIR TEXT [--ref head|base]    code at that revision
    grep    DIR TEXT                      stored diffs and discussions
    show    DIR --description | --policy

Re-running take into the same DIR also prints what changed. Long output is paged;
pages can be requested together.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from reviewlib import snapshot
from reviewlib.gitlab import TransportError, connect


def _connection(args, state=None):
    if state and state["mode"] == "local":
        return None
    host = args.host or (state["host"] if state else None)
    return connect(host, args.token_env, args.glab)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("take", "index", "diff", "threads", "file", "search", "grep", "show"):
        command = commands.add_parser(name)
        command.add_argument("--page", type=int, default=1)
        command.add_argument("--budget", type=int, default=snapshot.BUDGET,
                             help="characters per page; set to this host's shell-output limit")
        command.add_argument("--host")
        command.add_argument("--token-env")
        command.add_argument("--glab", action="store_true")
        if name == "take":
            command.add_argument("--mr")
            command.add_argument("--local", action="store_true")
            command.add_argument("--base")
            command.add_argument("--head")
            command.add_argument("--repo", default=".")
            command.add_argument("--out", type=Path, required=True)
            continue
        command.add_argument("dir", type=Path)
        if name in ("diff", "threads"):
            command.add_argument("names", nargs="*")
        if name in ("file", "search", "grep"):
            command.add_argument("term")
        if name in ("file", "search"):
            command.add_argument("--ref", default="head")
        if name == "show":
            command.add_argument("--description", action="store_true")
            command.add_argument("--policy", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.budget < 1000:
            raise snapshot.SnapshotError("--budget must be at least 1000")
        if args.command == "take":
            if args.local:
                if not args.base:
                    raise snapshot.SnapshotError("--local needs --base")
                previous = snapshot.fetch_local(args.repo, args.base, args.head, args.out)
            else:
                if not args.mr:
                    raise snapshot.SnapshotError("name the merge request with --mr, or use --local")
                previous = snapshot.fetch(_connection(args), args.mr, args.out)
            items = snapshot.index(args.out)
            if previous:
                items = snapshot.delta(previous, snapshot.load(args.out)) + items
            command = f"snapshot.py index {args.out}"
        else:
            out = args.dir
            state = snapshot.load(out)
            command = f"snapshot.py {args.command} {out} " + " ".join(getattr(args, "names", []))
            if args.command == "index":
                items = snapshot.index(out)
            elif args.command == "diff":
                items = snapshot.diff_items(out, args.names)
            elif args.command == "threads":
                items = snapshot.thread_items(out, args.names)
            elif args.command == "grep":
                items = snapshot.grep(out, args.term)
            elif args.command == "show":
                if args.policy:
                    path = out / "policy.md"
                    items = [path.read_text(encoding="utf-8") if state["policy"] else "no project policy"]
                else:
                    items = [state["description"] or "(empty description)"]
            else:
                cached = args.command == "file" and state["mode"] == "local"
                transport = None if cached else _connection(args, state)
                if args.command == "search":
                    items = snapshot.search(out, args.term, args.ref, transport)
                else:
                    text = snapshot.file_text(out, args.term, args.ref, transport)
                    numbered = "\n".join(f"{n}: {line}" for n, line in enumerate(snapshot.lines_of(text), 1))
                    items = [f"### {args.term} at {args.ref}\n{numbered}"]
        output = snapshot.page(items, args.page, args.budget, command.strip())
        sys.stdout.buffer.write(output.encode("utf-8") + b"\n")
        return 0
    except (snapshot.SnapshotError, TransportError) as error:
        sys.stderr.write(f"{error}\n")
        return 2
    except Exception as error:
        sys.stderr.write(f"{type(error).__name__}: {error}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
