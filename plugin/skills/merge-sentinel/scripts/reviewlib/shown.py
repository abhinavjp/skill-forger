"""What of the change was actually put in front of the reviewer. A result needs all of it."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import snapshot, sources


def _load(out: Path) -> dict | None:
    try:
        return json.loads((Path(out) / "shown.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def record(outs: list, pages: list, number: int) -> None:
    """Page number of this output was printed: note each file whose diff is now wholly shown."""
    key = hashlib.sha256("\x00".join(pages).encode("utf-8", "replace")).hexdigest()[:16]
    for out in outs:
        try:
            state, data = snapshot.load(out), _load(out) or {"pages": {}, "files": []}
            seen = set(data["pages"].get(key, [])) | {number}
            data["pages"][key] = sorted(seen)
            for entry in state["files"]:
                header = "### " + snapshot._file_line(entry)
                on = {n for n, text in enumerate(pages, 1) if header in text}
                if on and on <= seen and entry["hash"] not in data["files"]:
                    data["files"].append(entry["hash"])
            (Path(out) / "shown.json").write_text(json.dumps(data), encoding="utf-8")
        except (OSError, ValueError, snapshot.SnapshotError):
            continue


def missing(out: Path, state: dict) -> list[dict]:
    """Reviewable files whose diff was never printed and which were never opened.

    A diff is remembered by its hash, so after a new push only the changed ones need reading again.
    A folder with no record was not made by the snapshot command and is not checked.
    """
    data = _load(out)
    if data is None:
        return []
    opened = sources.read_paths(out)
    return [f for f in state["files"]
            if not f["generated"] and f["source"] != "unavailable" and f["bytes"]
            and f["hash"] not in data["files"] and f["path"] not in opened]
