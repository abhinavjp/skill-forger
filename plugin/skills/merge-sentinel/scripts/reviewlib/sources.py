"""Requirement sources a change cites, and the open merge requests it names.

Finding them is predictable work, so the script does it. A cited document is shown in the index or must
be read before approval; judging what it settles is the reviewer's job (basis.py).
"""
from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path

from . import snapshot
from .gitlab import TransportError

MAX_FILES = 15  # changed files whose own text is scanned for citations
MAX_SOURCES = 8
MAX_REFS = 5
INLINE_EACH, INLINE_TOTAL = 3000, 8000  # characters shown in the index
MR_REF = re.compile(r"(?<![\w/.-])((?:[\w.-]+(?:/[\w.-]+)+)?)!(\d+)\b")
DOC = re.compile(r"(?<![\w/.\\-])((?:\.{1,2}/)?(?:[\w.-]+/)*[\w.-]+\.(?:md|markdown|rst|adoc|txt))(?![\w/-])", re.I)
SKIP = re.compile(r"(?:^|/)(?:readme|changelog|license|licence|contributing|code_of_conduct|notice)[^/]*$", re.I)


def _candidates(text: str) -> list[str]:
    return [m.group(1) for m in DOC.finditer(text)]


def _head_text(out: Path, path: str, transport) -> str | None:
    try:
        return snapshot.file_text(out, path, "head", transport, mark=False)
    except (snapshot.SnapshotError, TransportError, OSError):
        return None


def _open_references(state: dict, transport) -> list[dict]:
    """Other merge requests the description, title or commits name that are still open."""
    if state["mode"] != "gitlab" or transport is None:
        return []
    text = "\n".join([state["description"], state["mr"]["title"], *state["commits"]])
    found, refs = [], []
    for project, iid in MR_REF.findall(text):
        name = f"{project or state['project']}!{iid}"
        if name != f"{state['project']}!{state['iid']}" and name not in found:
            found.append(name)
    for name in found[:MAX_REFS]:
        project, iid = name.rsplit("!", 1)
        try:
            info = transport.get_json(f"projects/{urllib.parse.quote(project, safe='')}/merge_requests/{iid}")
        except (TransportError, ValueError):
            continue
        if info.get("state") == "opened":
            refs.append({"id": f"D{len(refs) + 1}", "mr": name, "title": " ".join(str(info.get("title") or "").split())[:100]})
    return refs


def collect(out: Path, transport) -> None:
    """Write sources.json: cited documents, which fit in the index, and their open lines."""
    state = snapshot.load(out)
    citing: dict[str, list[str]] = {}

    def cite(text: str, where: str, base: str = "") -> None:
        for raw in _candidates(text):
            names = [raw.lstrip("./")] if not raw.startswith("..") else []
            if base and "/" in base:  # next to the citing file
                folder = base.rsplit("/", 1)[0]
                names.append(str(Path(folder, raw).as_posix()).replace("/./", "/"))
            for name in names:
                if name and not SKIP.search(name) or (where == "description" and name):
                    citing.setdefault(name, []).append(where)

    if state["mode"] == "gitlab":
        cite(state["description"] + "\n" + state["mr"]["title"], "description")
        cite("\n".join(state["commits"]), "commit messages")
        for thread in state["threads"]:
            if not thread["system"]:
                cite(snapshot.thread_text(out, thread), "a discussion")
    changed = {f["path"] for f in state["files"]}
    scanned = 0
    for entry in state["files"]:
        if entry["kind"] == "deleted":
            continue
        cite(snapshot.diff_text(out, entry), entry["path"], entry["path"])
        if scanned < MAX_FILES:
            text = _head_text(out, entry["path"], transport)
            scanned += 1
            if text:
                cite(text, entry["path"], entry["path"])
    refs = _open_references(state, transport)
    sources, shown = [], 0
    for path, where in citing.items():
        if path in changed or len(sources) >= MAX_SOURCES:
            continue
        text = _head_text(out, path, transport)
        if not text:
            continue
        number = len(sources) + 1
        inline = len(text) <= INLINE_EACH and shown + len(text) <= INLINE_TOTAL
        shown += len(text) if inline else 0
        sources.append({"id": f"S{number}", "path": path, "cited_by": sorted(set(where))[:3], "chars": len(text),
                        "inline": inline})
    try:
        (Path(out) / "sources.json").write_text(json.dumps({"sources": sources, "refs": refs}, indent=1),
                                                encoding="utf-8")
    except OSError:
        pass


def load(out: Path) -> list[dict]:
    path = Path(out) / "sources.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("sources") or []
    except (OSError, ValueError):
        return []


def references(out: Path) -> list[dict]:
    path = Path(out) / "sources.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("refs") or []
    except (OSError, ValueError):
        return []


def read_paths(out: Path) -> set[str]:
    path = Path(out) / "reads.json"
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def mark_read(out: Path, path: str) -> None:
    try:
        seen = read_paths(out)
        if path not in seen:
            (Path(out) / "reads.json").write_text(json.dumps(sorted(seen | {path})), encoding="utf-8")
    except OSError:
        pass


def unread(out: Path) -> list[str]:
    """Cited documents neither shown in the index nor opened with the file command."""
    seen = read_paths(out)
    return [s["path"] for s in load(out) if not s["inline"] and s["path"] not in seen]


def index_items(out: Path) -> list[str]:
    sources, refs = load(out), references(out)
    items = []
    if refs:
        items.append("Merge requests named in the description, title or commits that are still open. For each id, "
                     'add to the round\'s "facts": "item N" (a dependency item, if this change needs it merged first) '
                     'or "not relevant: <why>":\n' + "\n".join(f"{r['id']} {r['mr']}: {r['title']}" for r in refs))
    if not sources:
        return items
    seen = read_paths(out)
    items.append("Requirement sources this change cites (read them before approving):")
    for s in sources:
        label = f"{s['id']} {s['path']} (cited by {', '.join(s['cited_by'])}, {s['chars']} chars)"
        if s["inline"]:
            text = snapshot.file_text(out, s["path"], "head", None, mark=False)
            items.append(f"--- {label}\n{text.rstrip()}")
        else:
            state = "read" if s["path"] in seen else f"not shown: read it with: snapshot.py file {out} {s['path']}"
            items.append(f"--- {label}: {state}")
    return items
