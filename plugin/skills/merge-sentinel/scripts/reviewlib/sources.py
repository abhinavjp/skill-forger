"""Requirement sources a change cites, and the open merge requests it names.

Finding them is predictable work, so the script does it. A cited document is shown in the index or must
be read before approval; judging what it settles is the reviewer's job (basis.py).
"""
from __future__ import annotations

import posixpath
import re
import urllib.parse
from pathlib import Path

from . import shown, snapshot
from .gitlab import TransportError
from .models import atomic_write_json

MAX_FILES = 15  # changed files whose own text is scanned for citations
MAX_REFS = 50  # looked up; the rest is listed as unreadable
INLINE_EACH, INLINE_TOTAL = 3000, 8000  # characters shown in the index
MR_URL = re.compile(r"https?://([\w.:-]+)/([\w./-]+?)/(?:-/)?merge_requests/(\d+)")
MR_REF = re.compile(r"(?<![\w/.-])((?:[\w.-]+(?:/[\w.-]+)+)?)!(\d+)\b")
DOC = re.compile(r"(?<![\w/.\\-])((?:\.{1,2}/)?(?:[\w.-]+/)*[\w.-]+\.(?:md|markdown|rst|adoc|txt))(?![\w/-])", re.I)
SKIP = re.compile(r"(?:^|/)(?:readme|changelog|license|licence|contributing|code_of_conduct|notice)[^/]*$", re.I)


def _candidates(text: str) -> list[str]:
    return [m.group(1) for m in DOC.finditer(text)]


def _head_text(out: Path, path: str, transport) -> str | None:
    """"" when it is not there or empty, None when it could not be read."""
    try:
        return snapshot.file_text(out, path, "head", transport)
    except snapshot.Absent:
        return ""
    except (snapshot.SnapshotError, TransportError, OSError):
        return None


def _open_references(state: dict, transport) -> list[dict]:
    """Other merge requests the description, title or commits name, unless they are known not to be open."""
    if state["mode"] != "gitlab" or transport is None:
        return []
    text = "\n".join([state["description"], state["mr"]["title"], *state["commits"]])
    text = MR_URL.sub(lambda m: f" {m[2]}!{m[3]} " if m[1].lower() == state["host"].lower() else m[0], text)
    found, refs = [], []
    for project, iid in MR_REF.findall(text):
        name = f"{project or state['project']}!{iid}"
        if name != f"{state['project']}!{state['iid']}" and name not in found:
            found.append(name)
    for number, name in enumerate(found):
        project, iid = name.rsplit("!", 1)
        info, why = {}, "no state given"
        try:
            if number >= MAX_REFS:
                raise TransportError(f"more than {MAX_REFS} are named")
            info = transport.get_json(f"projects/{urllib.parse.quote(project, safe='')}/merge_requests/{iid}")
        except (TransportError, ValueError) as error:
            why = getattr(error, "status", 0) or error
        if not (isinstance(info, dict) and info.get("state")):
            title = f"could not be read ({why}), so it may still be open"
        elif info["state"] in ("opened", "locked"):
            title = " ".join(str(info.get("title") or "").split())[:100]
        else:
            continue
        refs.append({"id": f"D{len(refs) + 1}", "mr": name, "title": title})
    return refs


def collect(out: Path, transport) -> None:
    """Write sources.json: cited documents, which fit in the index, and their open lines."""
    state = snapshot.load(out)
    citing: dict[str, list[str]] = {}

    def cite(text: str, where: str, base: str = "") -> None:
        for raw in _candidates(text):
            names = [raw.lstrip("./")] if not raw.startswith("..") else []
            if base and "/" in base:  # next to the citing file
                names.append(posixpath.normpath(posixpath.join(base.rsplit("/", 1)[0], raw)))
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
    scanned = whole = 0
    for entry in state["files"]:
        if entry["kind"] == "deleted":
            continue
        cite(snapshot.diff_text(out, entry), entry["path"], entry["path"])
        if scanned < MAX_FILES:
            text = _head_text(out, entry["path"], transport)
            scanned += 1
            whole += text is not None
            if text:
                cite(text, entry["path"], entry["path"])
    refs = _open_references(state, transport)
    sources, used, notes, absent = [], 0, [], []
    target = (state["mr"].get("target_branch") if state["mode"] == "gitlab" and transport else "") or ""
    for path, where in citing.items():
        if path in changed or path.startswith("../"):
            continue
        text = _head_text(out, path, transport)
        if not text:
            if text is None:
                sources.append({"id": f"S{len(sources) + 1}", "path": path, "cited_by": sorted(set(where))[:3],
                                "chars": 0, "key": "", "inline": False})
            elif {"description", "commit messages", "a discussion"} & set(where):
                absent.append(path)
            continue
        number = len(sources) + 1
        inline = len(text) <= INLINE_EACH and used + len(text) <= INLINE_TOTAL
        used += len(text) if inline else 0
        sources.append({"id": f"S{number}", "path": path, "cited_by": sorted(set(where))[:3], "chars": len(text),
                        "key": snapshot.text_key(path, text), "inline": inline})
        if target and {"description", "commit messages", "a discussion"} & set(where):  # requirement text
            sources[-1]["target"] = snapshot.read_hash(snapshot._raw_file(transport, state["project"], path, target))
    if absent:
        notes.append("Cited, but not in the repository at head: " + ", ".join(absent[:8])
                     + (f" and {len(absent) - 8} more" if len(absent) > 8 else ""))
    present = sum(e["kind"] != "deleted" for e in state["files"])
    if whole < present:
        notes.append(f"Citations were looked for in every diff, but in the whole text of only {whole} of {present} "
                     "changed files.")
    save(out, sources, refs, notes)


def save(out: Path, sources: list, refs: list, notes: list = ()) -> None:
    """Without this file no result is given, so a failed write is an error."""
    atomic_write_json(Path(out) / "sources.json",
                      {"schema_version": snapshot.RECORDS, "sources": sources, "refs": refs,
                       "notes": list(notes)})


def _stored(out: Path, name: str) -> list:
    return (snapshot.record_file(Path(out) / "sources.json") or {}).get(name) or []


def moved(out: Path, state: dict, transport, target: str) -> str:
    """Why a cited requirement may say something else on the target branch than it did at take, or ""."""
    for source in load(out):
        if "target" in source and source["target"] != snapshot.read_hash(
                snapshot._raw_file(transport, state["project"], source["path"], target)):
            return (f"{snapshot.printable(source['path'])}, which the change cites, changed on the target branch "
                    "after the snapshot or could not be read")
    return ""


def load(out: Path) -> list[dict]:
    return _stored(out, "sources")


def references(out: Path) -> list[dict]:
    return _stored(out, "refs")


def unread(out: Path) -> list[str]:
    """Cited documents printed neither in the index nor with the file command."""
    keys = shown.seen(out)
    return [s["path"] for s in load(out) if s["key"] not in keys]


def index_items(out: Path) -> list[str]:
    sources, refs = load(out), references(out)
    items = []
    if refs:
        items.append("Merge requests named in the description, title or commits that are, or may be, still open. For each id, "
                     'add to the round\'s "facts": "item N" (a dependency item, if this change needs it merged first) '
                     'or "not relevant: <why>":\n' + "\n".join(f"{r['id']} {r['mr']}: {r['title']}" for r in refs))
    items.extend(_stored(out, "notes"))
    if not sources:
        return items
    keys = shown.seen(out)
    items.append("Requirement sources this change cites (read them before approving):")
    for s in sources:
        name, cited = snapshot.printable(s["path"]), snapshot.printable(", ".join(s["cited_by"]))
        label = f"{s['id']} {name} (cited by {cited}, {s['chars']} chars)"
        if not s["key"]:
            items.append(f"--- {s['id']} {name} (cited by {cited}): COULD NOT BE READ")
        elif s["inline"]:
            text = snapshot.file_text(out, s["path"], "head", None)
            item = snapshot.keyed(f"--- {label}\n{text.rstrip()}", snapshot.text_key(s["path"], text))
            item.numbers = snapshot._file_numbers(item.keys[0], text.rstrip())
            items.append(item)
        else:
            state = "read" if s["key"] in keys else f"not shown: read it with: snapshot.py file {snapshot.quoted(out)} {snapshot.quoted_path(s['path'])}"
            items.append(f"--- {label}: {state}")
    return items
