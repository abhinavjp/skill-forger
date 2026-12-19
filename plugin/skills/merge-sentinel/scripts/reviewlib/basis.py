"""What an approval rests on, with its evidence. The reviewer judges; the script checks the quotes exist."""
from __future__ import annotations

import re
from pathlib import Path

from . import snapshot
from .gitlab import TransportError

REQUIRED = True
ASK = ('"relies_on": every value, unit, rule, or behaviour of other code that this change is only right if, and '
       'that its own lines do not show. Each entry is {"fact": "...", "at": "path:line" or "description", '
       '"quote": "<words copied from there that settle it>"} or, when nothing you can read settles it, '
       '{"fact": "...", "status": "open", "item": N} with a defect, deciding question or dependency. Use [] only '
       "if there is nothing of the kind.")


def _plain(text: str) -> str:
    return " ".join(re.sub(r"(?m)^[+\- ]|[*`>#]", " ", text).split()).lower()


def _read(out: Path, state: dict, at: str, transport) -> str | None:
    """The text an entry points to, or None when it cannot be read."""
    name = re.sub(r":[0-9\-]+$", "", at.strip())
    if name.lower().startswith(("description", "title", "commit")):
        return "\n".join([state.get("description") or "", (state.get("mr") or {}).get("title") or ""]
                         + list(state.get("commits") or []))
    if re.match(r"(thread )?T\d+$", name, re.I):
        number = int(name.split("T")[-1].split("t")[-1])
        found = [t for t in state.get("threads") or [] if t["number"] == number]
        return snapshot.thread_text(out, found[0]) if found else None
    texts = [snapshot.diff_text(out, f) for f in state["files"] if name in (f["path"], f["old_path"])]
    for ref in ("head", "base"):
        try:
            texts.append(snapshot.file_text(out, name, ref, transport, mark=False))
            break
        except (snapshot.SnapshotError, TransportError, OSError, ValueError):
            continue
    return "\n".join(texts) if texts else None


def problems(out: Path, state: dict, batch: dict, transport) -> list[str]:
    """Only a round that would approve is asked: a held one already says what is wrong."""
    items = [i for i in batch.get("items") or [] if isinstance(i, dict)]
    if not REQUIRED or any(i.get("type") == "defect" or (i.get("type") == "question" and i.get("decides") is True)
                           for i in items):
        return []
    given = batch.get("relies_on")
    if not isinstance(given, list):
        return ["this round would approve the code. Add " + ASK]
    found = []
    for number, entry in enumerate(given, 1):
        label = f"relies_on {number}"
        if not (isinstance(entry, dict) and str(entry.get("fact") or "").strip()):
            found.append(f"{label}: needs a fact")
        elif str(entry.get("status") or "").lower() in ("open", "unknown"):
            found.append(f"{label} \"{str(entry['fact'])[:80]}\": it is open, so the change cannot be approved as it "
                         "stands. File the item that raises it: a defect, a question with decides: true, or a "
                         "dependency.")
        else:
            quote, at = _plain(str(entry.get("quote") or "")), str(entry.get("at") or "")
            text = _read(out, state, at, transport) if at and len(quote) >= 6 else None
            if text is None or quote not in _plain(text):
                found.append(f"{label} \"{str(entry['fact'])[:80]}\": {at or 'no location'} does not contain that "
                             "quote. Copy the words from a file or the description you read; if nothing settles the "
                             'fact, set "status": "open" and raise the item.')
    return found
