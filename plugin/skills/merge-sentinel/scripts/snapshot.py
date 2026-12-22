"""Take a complete evidence snapshot once, then read only what a question needs.

    take    --mr GROUP/PROJECT!IID [--mr ...] [--host H] [--token-env NAME | --glab] [--out DIR] [--brief]
    take    --local --base REF [--head REF] [--repo PATH] [--out DIR]
    take    ... --policy PATH        a review policy the user named: absolute is a local file, else target branch
    index   DIR... [--full]          reprint what take printed
    log     DIR JOB_ID               full log of a failed job
    find    DIR NAME                 projects, e.g. where a dependency lives
    diff    DIR [PATH|F# ...]        no names: every reviewable diff
    threads DIR [T# ...]             no names: every human discussion
    file    DIR PATH... [--ref head|base|TAG] [--project OTHER]
    search  DIR TEXT... [--ref head|base]  code at that revision
    grep    DIR TEXT...                    stored diffs and discussions
    show    DIR --description | --policy

Without --out, take makes a new folder for this review, so two reviews never share one.
Re-running take with --out DIR also prints what changed since. Long output is paged;
pages can be requested together.
"""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path

from reviewlib import shown, snapshot, sources, usages
from reviewlib.gitlab import TransportError, connect


def _connection(args, state=None):
    if state and state["mode"] == "local":
        return None
    host = args.host or (state["host"] if state else None)
    return connect(host, args.token_env, args.glab)


def _command(args) -> str:
    """The same command again, for the page footer: other arguments would give other pages."""
    words = list(getattr(args, "names", [])) + list(getattr(args, "term", [])) + [getattr(args, "job", "")]
    for option in ("ref", "project", "token_env", "budget"):
        value = getattr(args, option, None)
        if value and value != {"ref": "head", "budget": snapshot.BUDGET}.get(option):
            words += ["--" + option.replace("_", "-"), str(value)]
    words += ["--" + flag for flag in ("glab", "description", "policy", "full") if getattr(args, flag, False)]
    folders = args.dir if isinstance(args.dir, list) else [args.dir]
    return " ".join([f"snapshot.py {args.command}", *map(str, folders),
                     *(f'"{w}"' if re.search(r"[^\w./:@=-]", w) else w for w in words if w)])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("take", "index", "diff", "threads", "file", "search", "grep", "show", "log", "find"):
        command = commands.add_parser(name)
        command.add_argument("--page", type=int, default=1)
        command.add_argument("--budget", type=int, default=snapshot.BUDGET,
                             help="characters per page, when this host's shell shows fewer than %(default)s")
        command.add_argument("--host")
        command.add_argument("--token-env")
        command.add_argument("--glab", action="store_true")
        if name == "take":
            command.add_argument("--mr", action="append", help="repeat for several merge requests")
            command.add_argument("--brief", action="store_true", help="index only, without diffs")
            command.add_argument("--local", action="store_true")
            command.add_argument("--base")
            command.add_argument("--head")
            command.add_argument("--repo", default=".")
            command.add_argument("--policy", help="a review policy the user named: an absolute path is a local "
                                 "file, a relative one is read from the target branch")
            command.add_argument("--out", type=Path, help="only to snapshot again into the same folder")
            continue
        if name == "index":
            command.add_argument("dir", type=Path, nargs="+")
            command.add_argument("--full", action="store_true")
            continue
        command.add_argument("dir", type=Path)
        if name == "log":
            command.add_argument("job")
        if name in ("diff", "threads"):
            command.add_argument("names", nargs="*")
        if name in ("file", "search", "grep", "find"):
            command.add_argument("term", nargs="+", help="several are answered in one call")
        if name in ("file", "search"):
            command.add_argument("--ref", default="head")
            command.add_argument("--project", help="another project, such as a shared library")
        if name == "show":
            command.add_argument("--description", action="store_true")
            command.add_argument("--policy", action="store_true")
    args = parser.parse_args(argv)
    try:
        if not 1000 <= args.budget <= snapshot.BUDGET:  # a longer page would be cut before the reviewer sees it
            raise snapshot.SnapshotError(f"--budget must be from 1000 to {snapshot.BUDGET}")
        if args.command == "take":
            full = not args.brief
            if args.out is None:
                args.out = Path(tempfile.mkdtemp(prefix="merge-sentinel-"))
            if args.local:
                if not args.base:
                    raise snapshot.SnapshotError("--local needs --base")
                targets = [(args.out, snapshot.fetch_local(args.repo, args.base, args.head, args.out, args.policy))]
            else:
                if not args.mr:
                    raise snapshot.SnapshotError("name the merge request with --mr, or use --local")
                transport, targets = _connection(args), []
                for mr in args.mr:
                    out = args.out if len(args.mr) == 1 else args.out / re.sub(r"[^A-Za-z0-9.-]+", "_", mr)
                    targets.append((out, snapshot.fetch(transport, mr, out, args.policy)))
            for out, _ in targets:
                usages.collect(out, None if args.local else transport)
                sources.collect(out, None if args.local else transport)
            for out, _ in targets:
                snapshot.finish(out)
            items = []
            for out, previous in targets:
                items.append(f"===== snapshot {out}")
                if previous:
                    items.extend(snapshot.delta(previous, snapshot.load(out)))
                items.extend(snapshot.index(out, full and not previous))
            command = _command(argparse.Namespace(command="index", dir=[o for o, _ in targets], budget=args.budget,
                                                  full=full and not any(previous for _, previous in targets)))
        elif args.command == "index":
            items = []
            for out in args.dir:
                items.append(f"===== snapshot {out}")
                items.extend(snapshot.index(out, args.full))
            command = _command(args)
        else:
            out = args.dir
            state = snapshot.load(out)
            command = _command(args)
            if args.command == "log":
                items = [snapshot.log_text(out, args.job)]
            elif args.command == "find":
                items = [line for term in args.term
                         for line in snapshot.find_projects(out, term, _connection(args, state))]
            elif args.command == "diff":
                items = snapshot.diff_items(out, args.names)
            elif args.command == "threads":
                items = snapshot.thread_items(out, args.names)
            elif args.command == "grep":
                items = [line for term in args.term for line in snapshot.grep(out, term)]
            elif args.command == "show":
                items = snapshot.show_items(out, args.policy)
            else:
                cached = args.command == "file" and state["mode"] == "local"
                transport = None if cached else _connection(args, state)
                items = []
                for term in args.term:
                    if args.command == "search":
                        items.append(snapshot.search_item(out, term, args.ref, transport, args.project,
                                                          label=len(args.term) > 1))
                        continue
                    try:
                        items.append(snapshot.file_item(out, term, args.ref, transport, args.project))
                    except snapshot.SnapshotError as error:
                        if len(args.term) == 1:
                            raise
                        items.append(f"### {term} at {args.ref}: NOT READ: {error}")
        output = snapshot.page(items, args.page, args.budget, command)
        sys.stdout.buffer.write(output.encode("utf-8") + b"\n")
        sys.stdout.buffer.flush()  # only what left this process counts as shown
        outs = [o for o, _ in targets] if args.command == "take" else args.dir if args.command == "index" else [args.dir]
        shown.record(outs, items, args.budget, args.page)
        return 0
    except (snapshot.SnapshotError, TransportError) as error:
        sys.stderr.write(f"{error}\n")
        return 2
    except Exception as error:
        sys.stderr.write(f"{type(error).__name__}: {error}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
