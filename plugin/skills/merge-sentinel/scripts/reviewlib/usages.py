"""Where the changed names are used elsewhere: the lines a diff does not show."""
from __future__ import annotations

import re
from pathlib import Path

from . import snapshot
from .gitlab import Transport, TransportError

MAX_NAMES = 8
MAX_HITS = 6
MAX_DIRS = 5
MAX_NEIGHBOURS = 15
MAX_TREE = 500  # entries asked for before a repository counts as large
MAX_LISTED = 150  # files named one by one
MAX_FOLDERS = 40
MAX_CHARS = 20_000  # of the whole list, so that it stays within a printed page
CODE = re.compile(r"\.(?:[cm]?[jt]sx?|vue|svelte|py|rb|go|rs|java|kt|cs|php|swift|scala|sql)$")
OTHER_CODE = re.compile(r"\.(?:[ch]|cc|cpp|cxx|hh|hpp|mm?|dart|razor|cshtml|vb|fs|lua|pl|pm|exs?|erl|hs|clj|groovy|jl|r|"
                        r"sh|ps1|sol|zig)$", re.I)
DECLARATION = re.compile(
    r"^(?P<indent>\s*)(?P<export>export\s+(?:default\s+)?)?"
    r"(?:(?:public|private|protected|internal|static|async|abstract|override|virtual|sealed|final|pub)\s+)*"
    r"(?P<kind>function\*?|def|class|interface|type|enum|struct|func|fn|const|let|var|val)\s+(?P<name>[A-Za-z_]\w+)")
METHOD = re.compile(r"^\s*(?:(?:public|internal|protected)\s+)(?:(?:static|async|virtual|override|sealed|final)\s+)*"
                    r"[\w<>\[\],.?]+\s+(?P<name>[A-Za-z_]\w+)\s*\(")
COMMON = {"test", "tests", "main", "data", "result", "value", "values", "index", "item", "items", "name", "type",
          "config", "options", "handler", "request", "response", "error", "self", "this", "init", "setup", "props"}
IMPORT = re.compile(r"^\s*(?:import\b|from\s+\S+\s+import\b|using\b|export\s+\*|}\s*from\b)")


def _declared(line: str) -> str:
    found = DECLARATION.match(line)
    if found:  # an indented local variable has no users elsewhere
        local = found["kind"] in ("const", "let", "var", "val") and found["indent"] and not found["export"]
        return "" if local else found["name"]
    found = METHOD.match(line)
    return found["name"] if found else ""


def changed_names(diff: str) -> tuple[list[str], list[str]]:
    """Names whose declaration line changed or went, then names whose body changed.

    A name that only appears on added lines is new: nothing depended on it before.
    """
    declared: list[str] = []
    enclosing: list[str] = []
    current = ""
    for line in diff.split("\n"):
        if line.startswith("@@"):
            current = _declared(line.split("@@", 2)[-1].strip())
            continue
        if not line or line[0] not in " +-" or line.startswith(("+++", "---")):
            continue
        name = _declared(line[1:])
        if name:
            current = name
        if line[0] != " " and line[1:].strip() and current:
            (declared if name else enclosing).append(current)
    old = {_declared(l[1:]) for l in diff.split("\n") if l.startswith((" ", "-"))}
    old |= {_declared(l.split("@@", 2)[-1].strip()) for l in diff.split("\n") if l.startswith("@@")}
    keep = lambda names: [n for n in dict.fromkeys(names)
                          if n in old and len(n) > 3 and n.lower() not in COMMON]
    return keep(declared), [n for n in keep(enclosing) if n not in declared]


def _hits(out: Path, state: dict, name: str, transport: Transport | None) -> tuple[list[tuple[str, int, str]], bool]:
    word = re.compile(rf"(?<![A-Za-z0-9_$]){re.escape(name)}(?![A-Za-z0-9_$])")
    found: list[tuple[str, int, str]] = []
    more = False
    if state["mode"] == "local":
        for line in snapshot.search(out, name, "head", None):
            parts = line.split(":", 3)
            if state["worktree"] is False and len(parts) == 4:
                parts = parts[1:]  # git grep REV prefixes the revision
            if len(parts) >= 3 and parts[1].isdigit():
                found.append((parts[0], int(parts[1]), ":".join(parts[2:])))
    else:
        page = transport.get_json(f"projects/{snapshot._project(state['project'])}/search",
                                  {"scope": "blobs", "search": name, "ref": state["refs"]["head_sha"],
                                   "per_page": 20})
        if not isinstance(page, list):
            raise TransportError("the search gave no list of results")
        more = len(page) >= 20 or bool(transport.next_page)
        for hit in page:
            for offset, text in enumerate(str(hit.get("data", "")).split("\n")):
                found.append((str(hit.get("path")), int(hit.get("startline") or 1) + offset, text))
    seen, kept = set(), []
    for path, number, text in found:
        if (path, number) in seen or not word.search(text) or IMPORT.match(text) or _declared(text) == name:
            continue
        seen.add((path, number))
        kept.append((path, number, text.strip()[:160]))
    return kept, more


def _listed(state: dict, transport: Transport | None, folder: str, recursive: bool) -> tuple[list[str], bool]:
    """Paths at head (folders end in /), and whether that is all of them. The server is asked for MAX_TREE at most."""
    if state["mode"] == "local":
        spec = state["refs"]["head_sha"] + ("" if recursive else f":{folder}")
        rows = snapshot._git(state["repo"], "ls-tree", *(["-r"] if recursive else []), spec).splitlines()
        found = [(kind.split()[1], name) for kind, name in (row.split("\t", 1) for row in rows)]
        if folder:
            found = [(kind, f"{folder}/{name}") for kind, name in found]
        more = False
    else:
        path = f"projects/{snapshot._project(state['project'])}/repository/tree"
        params = {"path": folder, "ref": state["refs"]["head_sha"]}
        if recursive:
            params["recursive"] = "true"
        rows, more = [], True
        for page in range(1, MAX_TREE // 100 + 1):
            batch = transport.get_json(path, dict(params, per_page=100, page=page))
            if not isinstance(batch, list):
                raise TransportError("the tree gave no list")
            rows += batch
            more = len(batch) >= 100 if transport.next_page is None else bool(transport.next_page)
            if not more:
                break
        found = [(i.get("type"), str(i.get("path"))) for i in rows]
    return [name + ("/" if kind == "tree" else "") for kind, name in found
            if kind == "blob" or kind == "tree" and not recursive], not more


def layout(out: Path, state: dict, transport: Transport | None) -> list[str]:
    """The unchanged files by folder. A large repository: the changed folders, the root and the other folders' names."""
    changed = {e["path"] for e in state["files"]} | {e.get("old_path") for e in state["files"]}
    wanted = sorted((e for e in state["files"] if not e["generated"] and e["kind"] != "deleted"),
                    key=lambda e: e["kind"] not in ("added", "untracked"))  # a new file has no history to lean on
    near = list(dict.fromkeys([e["path"].rpartition("/")[0] for e in wanted]))
    skipped, near = len(near[MAX_DIRS:]), list(dict.fromkeys(near[:MAX_DIRS] + [""]))
    folders: dict[str, list[str]] = {}
    lines, others = [], []
    try:
        paths, complete = _listed(state, transport, "", True)
    except (TransportError, snapshot.SnapshotError):
        paths, complete = [], False
    if complete:
        for path in paths:
            folders.setdefault(path.rpartition("/")[0], []).append(path)
        if len(paths) > MAX_LISTED:
            others = sorted((f for f in folders if f not in near), key=lambda f: (f.count("/"), f))
        else:
            near, skipped = list(dict.fromkeys(near + sorted(folders))), 0
    for folder in near:
        try:
            found, whole = (folders.get(folder, []), True) if complete else _listed(state, transport, folder, False)
        except (TransportError, snapshot.SnapshotError):
            lines.append(f"{snapshot.printable(folder or '.')}/: could not be listed")
            continue
        names_ = [snapshot.printable(p[len(folder) + 1 if folder else 0:]) for p in found if p not in changed]
        if names_:
            more = len(names_) - MAX_NEIGHBOURS
            rest = f" and {'' if whole else 'at least '}{more} more" if more > 0 else "" if whole else " and maybe more"
            lines.append(f"{snapshot.printable(folder or '.')}/: " + ", ".join(names_[:MAX_NEIGHBOURS]) + rest)
        elif not whole:
            lines.append(f"{snapshot.printable(folder or '.')}/: too large to list")
    if others:
        lines.append("Other folders (files in each): " + ", ".join(f"{snapshot.printable(f)}/ {len(folders[f])}" for f in others[:MAX_FOLDERS])
                     + (f" and {len(others) - MAX_FOLDERS} more folders" if len(others) > MAX_FOLDERS else ""))
    if skipped:
        lines.append(f"{skipped} more changed folders not listed")
    if lines:
        whole = complete and len(paths) <= MAX_LISTED
        lines.insert(0, f"Unchanged files in the {'whole repository' if whole else 'root and the changed folders'} "
                        "(names only; one may record how the changed code has to behave):")
    return lines


def _within(lines: list[str]) -> list[str]:
    """The lines that fit in MAX_CHARS, each whole, and how many did not."""
    kept, size = [], 0
    for line in lines:
        if size + len(line) < MAX_CHARS:
            kept.append(line)
            size += len(line) + 1
    if len(kept) < len(lines):
        kept.append(f"{len(lines) - len(kept)} more lines of this list left out, it is too long; "
                    "search <dir> <text> looks through the rest of the repository")
    return kept


def collect(out: Path, transport: Transport | None) -> None:
    """Write usages.txt beside the snapshot; say what was not searched."""
    target = out / "usages.txt"
    target.unlink(missing_ok=True)
    state = snapshot.load(out)
    ranked: list[tuple[int, int, str]] = []  # names in file, signature before body, name
    changed: dict[str, set[str]] = {}
    unparsed = []
    for entry in state["files"]:
        if entry["kind"] == "added" or snapshot.SURELY_GENERATED.search(entry["path"]):
            continue
        if entry["generated"] or not CODE.search(entry["path"]):
            if CODE.search(entry["path"]) or OTHER_CODE.search(entry["path"]):
                unparsed.append(entry["path"])
            continue
        diff = snapshot.diff_text(out, entry)
        first, second = changed_names(diff)
        # A file that changes one or two names was edited by hand; dozens are usually a sweep.
        ranked += [(len(first) + len(second), rank, name)
                   for rank, names_ in enumerate((first, second)) for name in names_]
        changed[entry["path"]] = {l[1:].strip() for l in diff.split("\n") if l.startswith("+")}
    names = list(dict.fromkeys(name for _, _, name in sorted(ranked, key=lambda r: r[:2])))
    lines, unused, failed = [], [], []
    for name in names[:MAX_NAMES]:
        try:
            hits, more = _hits(out, state, name, transport)
        except (TransportError, snapshot.SnapshotError) as error:
            failed.append(f"{name} ({error})")
            continue
        hits = [h for h in hits if h[2] not in changed.get(h[0], ())]  # added lines are in the diff already
        if not hits:
            if more:
                lines.append(f"{name}: the first 20 results show no other use, but there are more -> search <dir> {name}")
            else:
                unused.append(name)
            continue
        hits.sort(key=lambda h: (h[0] in changed, "test" in h[0].lower()))  # outside the change, not tests, first
        for path, number, text in hits[:MAX_HITS]:
            lines.append(f"{name} @ {snapshot.printable(path)}:{number}{' [changed file]' if path in changed else ''}: {text}")
        if more or len(hits) > MAX_HITS:
            lines.append(f"{name}: more uses exist -> search <dir> {name}")
    if unused:
        lines.append("No other use found (text search): " + ", ".join(unused))
    skipped = names[MAX_NAMES:]
    if skipped or failed:
        shown = ", ".join((failed + skipped)[:12])
        more_names = len(failed) + len(skipped) - 12
        lines.append(f"NOT searched: {shown}" + (f" and {more_names} more changed names" if more_names > 0 else ""))
    if unparsed:
        lines.append("NOT searched for uses (language not supported, or looks generated): " + ", ".join(map(snapshot.printable, unparsed[:8]))
                     + (f" and {len(unparsed) - 8} more" if len(unparsed) > 8 else ""))
    if lines:
        lines.insert(0, "Uses of changed names outside the changed lines (may still expect the old behaviour):")
    lines += layout(out, state, transport)
    lines = _within(lines)
    if lines:
        snapshot._write(target, "\n".join(lines))
