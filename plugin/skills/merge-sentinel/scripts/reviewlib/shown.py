"""What was actually put in front of the reviewer. A result needs all of it.

Every printed page leaves one small file in seen/, naming the parts of items it held, so parallel pages
cannot overwrite each other. An item counts once all its parts were printed. Items are named by their
content, so after a push only what changed has to be read again.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path

from . import snapshot
from .models import atomic_write_json


def _save(out: Path, parts: list) -> None:
    folder = Path(out) / "seen"
    folder.mkdir(exist_ok=True)
    atomic_write_json(folder / f"{uuid.uuid4().hex}.json", {"schema_version": snapshot.RECORDS, "parts": parts})


def record(outs: list, items: list, budget: int, number: int) -> None:
    """Page number of these items was written out."""
    parts = [list(p) for p in snapshot.pages_of(items, budget)[number - 1][1]]
    for out in outs if parts else []:
        _save(out, parts)


def remember(out: Path, keys: list) -> None:
    """These were shown whole, outside the snapshot command."""
    if keys:
        _save(out, [[key, "", 1, 1] for key in keys])


def seen(out: Path) -> set:
    """Keys of the items printed whole. A damaged record counts for nothing."""
    parts: dict = {}
    for path in (Path(out) / "seen").glob("*.json"):
        try:
            for key, digest, number, of in (snapshot.record_file(path) or {}).get("parts") or []:
                parts.setdefault((key, digest, of), set()).add(number)
        except (TypeError, ValueError):
            continue
    return {key for (key, _, of), numbers in parts.items() if len(numbers) == of}


def printed(keys: set, source: str) -> set:
    """Line numbers of this source that some printed page held whole."""
    start = f"lines:{source}:"
    return {int(n) for key in keys if key.startswith(start) and ":" not in key[len(start):]
            for n in key[len(start):].split(",")}


def terms(out: Path, state: dict) -> set:
    """What was searched for at this version of the code."""
    start = snapshot.search_key(state, "")
    return {key[len(start):] for key in seen(out) if key.startswith(start)}


def _listed(path: str, unread: str) -> bool:
    """The path, or a folder it is in, is named in unread."""
    folders = [path[:n + 1] for n, char in enumerate(path) if char == "/"]
    return path in unread or any(re.search(rf"(?<![\w./-]){re.escape(f)}(?![\w.-])", unread) for f in folders)


def _read(keys: set, state: dict, entry: dict) -> bool:
    """Its diff was printed, or the new file where the change removed nothing: that file shows no removed line."""
    diff, new = snapshot.entry_keys(state, entry)
    return diff in keys or (new in keys and not entry["removed"])


def missing(out: Path, state: dict, unread: str) -> list[str]:
    """What the reviewer never saw and did not list as unread, each with the command that prints it."""
    keys, found, folder = seen(out), [], snapshot.quoted(out)

    def need(what: str, command: str, name: str) -> None:
        found.append(f"{what} never printed. Read it (snapshot.py {command}), or list {name} in \"unread\" "
                     "with the reason.")

    for entry in state["files"]:
        if (not entry["generated"] and entry["source"] != "unavailable" and entry["bytes"]
                and entry["path"] not in unread and not _read(keys, state, entry)):
            need(f"F{entry['id']} {snapshot.printable(entry['path'])}: its diff was", f"diff {folder} F{entry['id']}", "it")
    for job in state.get("jobs") or []:
        if job["status"] != "failed" or not (Path(out) / "jobs" / f"{job['id']}.log").exists():
            continue
        if snapshot.log_key(job, snapshot.log_text(out, job["id"])) not in keys and str(job["name"]) not in unread:
            need(f"the log of failed job {snapshot.printable(job['name'])} was", f"log {folder} {job['id']}", "it")
    guessed = [e for e in state["files"] if e["generated"] and e["source"] != "unavailable" and e["bytes"]
               and not snapshot.SURELY_GENERATED.search(e["path"]) and not _listed(e["path"], unread)
               and not _read(keys, state, e)]
    if guessed:
        ids = " ".join(f"F{e['id']}" for e in guessed)
        need(f"{', '.join(snapshot.printable(e['path']) for e in guessed)}: only the name or the provider's flag says generated, and the "
             "diff was", f"diff {folder} {ids}", 'them or their folder, such as "dist/",')
    if state["description"] and snapshot.description_key(state) not in keys and "description" not in unread:
        need("the whole description was", f"show {folder} --description", '"description"')
    threads = [f"T{t['number']}" for t in state["threads"] if not t["system"] and f"thread:{t['hash']}" not in keys]
    threads = [t for t in threads if not re.search(rf"\b{t}\b", unread)]
    if threads:
        need(f"discussions {', '.join(threads)} were", f"threads {folder} {' '.join(threads)}", "them")
    if state["policy"] and snapshot.policy_key(out) not in keys and "policy" not in unread:
        need("the project policy was", f"show {folder} --policy", '"policy"')
    return found


def skipped(out: Path, state: dict, unread: str) -> list[str]:
    """What the result goes without and may: stated in the block, and it blocks nothing."""
    keys = seen(out)
    paths = [e["path"] for e in state["files"]
             if e["generated"] and e["source"] != "unavailable" and e["bytes"]
             and snapshot.SURELY_GENERATED.search(e["path"]) and not _listed(e["path"], unread)
             and not _read(keys, state, e)]
    found = list(state.get("notes") or [])
    if paths:
        more = f" and {len(paths) - 8} more" if len(paths) > 8 else ""
        found.append(f"generated or lock files, diff not printed: {', '.join(map(snapshot.printable, paths[:8]))}{more}")
    return found
