"""What an approval rests on, with its evidence. The reviewer judges; the script checks the quotes exist."""
from __future__ import annotations

import bisect
import re
from pathlib import Path

from . import shown, snapshot
from .gitlab import TransportError

REQUIRED = True
NEAR = 3  # lines a stated line may be off
POLICY = ".merge-sentinel/policy.md"
UNVERIFIABLE = "not verifiable here"
ASK = ('"relies_on": every value, unit, rule, or behaviour of other code that this change is only right if, and '
       'that its own lines do not show. Each entry is {"fact": "...", "at": "path:line" (base:path:line for the old version) or "description", '
       '"quote": "<words copied from there that settle it>"} or, when nothing you can read settles it, '
       '{"fact": "...", "status": "open", "item": N} with a dependency or a "not verifiable here" finding (an open '
       "fact with a failing path you traced is a finding with blocks: true instead). Use [] only if there is nothing "
       "of the kind.")


def blocking(item: object) -> bool:
    """A finding that holds the merge. Unsaid counts as holding; what could not be checked never does alone."""
    return (isinstance(item, dict) and item.get("type") in ("defect", "question")
            and item.get("blocks") is not False and item.get("status") != UNVERIFIABLE)


def unverifiable(entry: object, items: list) -> bool:
    """An open fact listed as not checked, by the "item" number of its finding."""
    number = entry.get("item") if isinstance(entry, dict) else None
    if type(number) is not int or not 1 <= number <= len(items) or is_settled(entry):
        return False
    item = items[number - 1]
    return isinstance(item, dict) and item.get("type") == "question" and item.get("status") == UNVERIFIABLE


def _plain(text: str) -> str:
    return " ".join(re.sub(r"(?m)^[+\- ]|[*`>#]", " ", text).split()).lower()


def _places(lines: dict, quote: str) -> list[int]:
    """Numbers of the lines where the quote starts. A gap between known lines is never bridged."""
    text, starts, numbers, last = "", [], [], None
    for number in sorted(lines):
        words = _plain(lines[number])
        if last is not None and number != last + 1:
            text += "\0 "
        last = number
        if words:
            starts.append(len(text))
            numbers.append(number)
            text += words + " "
    found, at = [], text.find(quote)
    while at >= 0:
        found.append(numbers[bisect.bisect_right(starts, at) - 1])
        at = text.find(quote, at + 1)
    return found


def _diff_lines(diff: str, side: str) -> dict:
    """Line number to text for the lines a diff shows of one side."""
    lines, number = {}, 0
    for line in diff.split("\n"):
        start = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", line)
        if start:
            number = int(start[1 if side == "base" else 2])
        elif number and line[:1] in (" ", "-" if side == "base" else "+"):
            lines[number] = line[1:]
            number += 1
    return lines


def added_lines(diff: str) -> set:
    """The numbers, in the new version, of the lines a diff adds."""
    added, number = set(), 0
    for line in diff.split("\n"):
        start = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", line)
        if start:
            number = int(start[1])
        elif number and line[:1] in (" ", "+"):
            if line[0] == "+":
                added.add(number)
            number += 1
    return added


def _wrong(places: list, first: int, last: int, at: str) -> str:
    """Why a quote found at these lines does not match the stated ones, or ""."""
    if not places:
        return f"{snapshot.printable(at)} does not contain that quote"
    if first and not any(first - NEAR <= n <= last + NEAR for n in places):
        return f"the quote is at line {', '.join(map(str, places[:3]))}, not at {snapshot.printable(at)}"
    return ""


def located(state: dict, at: str) -> tuple[str, str, int, int]:
    """What "at" points to, as (kind, name, first line, last line): one reading for every caller.

    Kinds: description, title, commit, thread, policy, head, base. A path the change touches is always a file.
    """
    place = re.fullmatch(r"(.*?)(?::(\d+)(?:-(\d+))?)?", at.strip(), re.S)
    name, first = place[1], int(place[2] or 0)
    last = max(first, int(place[3] or 0))
    if name not in {p for f in state["files"] for p in (f["path"], f["old_path"])}:
        word = re.fullmatch(r"(description|title|commit)s?(?:\s[^./\\]*)?", name, re.I)
        if word:
            return word[1].lower(), name, first, last
        thread = re.fullmatch(r"(?:thread )?T(\d+)", name, re.I)
        if thread:
            return "thread", thread[1], first, last
        if name in ("policy", policy_path(state)) and state["policy"]:
            return "policy", name, first, last
    side = "base" if name.startswith("base:") else "head"
    return side, name[5:] if side == "base" else name, first, last


def policy_path(state: dict) -> str:
    return (state.get("policy_source") or {}).get("path", POLICY)


def _said(out: Path, state: dict, kind: str, name: str) -> str:
    """The text of a location that is not a file."""
    if kind == "thread":
        return "\n".join(snapshot.thread_text(out, t) for t in state["threads"] if t["number"] == int(name))
    if kind == "policy":
        return snapshot.show_items(out, True)[0]
    return {"description": state.get("description") or "", "title": (state.get("mr") or {}).get("title") or "",
            "commit": "\n".join(state.get("commits") or [])}[kind]


def _check(out: Path, state: dict, at: str, quote: str, transport) -> str:
    """Why the quote is not evidence, or "". path:line is the new version, base:path:line the old one."""
    kind, name, first, last = located(state, at)
    changed = {p for f in state["files"] for p in (f["path"], f["old_path"])}
    if kind not in ("head", "base"):
        return _wrong(_places(dict(enumerate(_said(out, state, kind, name).split("\n"), 1)), quote), 0, 0, at)
    side = kind
    entry = next((f for f in state["files"] if name == f["path"] or (side == "base" and name == f["old_path"])), None)
    seen = shown.seen(out)
    if entry and snapshot.entry_keys(state, entry)[0] in seen:  # what the printed diff shows needs no request
        if not _wrong(_places(_diff_lines(snapshot.diff_text(out, entry), side), quote), first, last, at):
            return ""
    if entry and side == "base":
        name = entry["old_path"]
    try:
        text = snapshot.file_text(out, name, side, transport)
    except snapshot.Absent:
        return f"{snapshot.printable(name)} is not there at {side}" + (
            f"; for the old version write base:{snapshot.printable(name)}:<line>" if side == "head" and name in changed else "")
    except (snapshot.SnapshotError, TransportError, OSError, ValueError) as error:
        return f"{snapshot.printable(at)} could not be checked ({error}); run this again"
    lines = dict(enumerate(snapshot.lines_of(text), 1))
    wrong = _wrong(_places(lines, quote), first, last, at)
    opened = {snapshot.text_key(name, text, side)}
    if entry and side == "head":
        opened.add(snapshot.entry_keys(state, entry)[1])
    if wrong or opened & seen:
        return wrong
    # not all of it was printed: the lines on printed pages of the file or diff, and the hits of a search, count
    sources = [snapshot.text_key(name, text, side), snapshot.hit_source(state, side, name)]
    sources += [f"{snapshot.entry_keys(state, entry)[0]}:{side}"] if entry else []
    held = {n: lines[n] for source in sources for n in shown.printed(seen, source) if n in lines}
    if not _wrong(_places(held, quote), first, last, at):
        return ""
    return (f"those lines of {snapshot.printable(name)} were never printed. Read them first (snapshot.py file {snapshot.quoted(out)} {snapshot.quoted_path(name)}"
            f"{' --ref base' if side == 'base' else ''})")


def _end(lines: list, start: int, quote: str) -> int:
    """The line on which a quote that starts at `start` ends."""
    words = []
    for number in range(start, len(lines) + 1):
        words += _plain(lines[number - 1]).split()
        if quote in " ".join(words):
            return number
    return len(lines)


def _source(out: Path, state: dict, at: str, transport) -> list[str]:
    """The lines of what "at" points to; [] when it cannot be read, which the quote check reports."""
    kind, name = located(state, at)[:2]
    try:
        if kind not in ("head", "base"):
            return _said(out, state, kind, name).split("\n")
        if kind == "base":
            name = next((f["old_path"] for f in state["files"] if name == f["path"]), name)
        return snapshot.file_text(out, name, kind, transport).split("\n")
    except (snapshot.Absent, snapshot.SnapshotError, TransportError, OSError, ValueError):
        return []


def _not_done(source: list, first: int, last: int, quote: str, rule: str) -> str:
    """Why the quoted words do not record the gate as done: an unticked item, or words that read as still to do."""
    box = r"[\s>|]*(?:[-*+]|\d+[.)])?\s*\[%s\]"
    rule = rule.rstrip(" .!?;:,")

    def item(n: int) -> int:
        """The line a list item starts on, when line n only continues it."""
        start = n
        while start > 1 and source[start - 1][:1].isspace() and not re.match(box % r"[\sxX]", source[start - 1]) \
                and not re.match(r"\s*(?:[-*+]|\d+[.)])\s", source[start - 1]) and source[start - 2].strip():
            start -= 1
        return start if re.match(box % r"[\sxX]", source[start - 1]) else n

    spans = [source[item(n) - 1:_end(source, n, quote)] for n in _places(dict(enumerate(source, 1)), quote)
             if not first or first - NEAR <= n <= last + NEAR] or [[quote]]

    def unticked(span: list) -> bool:
        open_boxes = [line for line in span if re.search(r"\[\s\]", line)]  # before or after its words
        return bool(open_boxes) and (not any(re.match(box % "[xX]", line) for line in span)
                                     or any(rule and rule in _plain(line) for line in open_boxes))

    def pending(span: list) -> bool:
        said = _plain("\n".join(line for line in span if not re.match(box % "[xX]", line)))  # wrapped or not
        restated = bool(rule) and rule in said
        rest = re.sub(r"\b(?:(?:no|nothing|none)(?:\s+(?:longer|\w+s))?|not)\s+(?:is\s+)?(?:outstanding|pending|awaiting)\b|\bnot\s+blocked\b|\bnothing(?:\s+(?:left|else|more))?\s+to[- ]do\b",
                      " ", said.replace(rule, " ") if restated else said)
        # a status word counts however the gate is worded; a bare "not" only beside the gate's own words
        words = "pending|todo|tbd|awaiting|outstanding|yet" + ("|not" if restated else "")
        return bool(re.search(r"\b(?:%s)\b|\bto[- ]do\W*$" % words, rest))

    if all(unticked(span) for span in spans):
        return "that is an unticked checklist item"
    if all(pending(span) for span in spans):
        return "those words read as still to be done"
    return ""


def gate_problems(out: Path, state: dict, batch: dict, transport) -> list[str]:
    """A met gate may give the words that show it: they are checked like any other quote.

    A basis in free words is not: it may rest on a job, a ticket or what the user said, which the snapshot
    does not hold, and a guess at which words are a quote would refuse honest answers.
    """
    found, rules = [], {gate["id"]: _plain(gate["text"]) for gate in state.get("gates") or []}
    for key, answer in (batch.get("gates") or {}).items():
        if answer.get("state") != "met" or not ("at" in answer or "quote" in answer):
            continue
        quote, at = _plain(str(answer.get("quote") or "")), str(answer.get("at") or "")
        kind, name, first, last = located(state, at)
        short = not at.strip() or len(quote) < 6
        if kind not in ("head", "base"):
            first = last = 0
        undone = "" if short else _not_done(_source(out, state, at, transport), first, last, quote, rules.get(key, ""))
        wrong = ("it needs a location and a quote of at least 6 characters" if short
                 else undone if undone
                 else "the policy states the gate and cannot show that it is met"
                 if kind == "policy" or name in (POLICY, policy_path(state))
                 else "that quotes the gate itself, which does not show that it is met" if quote in rules.get(key, "")
                 else _check(out, state, at, quote, transport))
        if wrong:
            found.append(f"gate {key}: {wrong}. Copy the words from what you read, or leave out at and quote and "
                         "state the fact in basis; if nothing shows it, the gate is unknown")
    return found


def awaited(entry: object, items: list) -> dict | None:
    """The dependency item an open fact waits for, named by its "item" number."""
    number = entry.get("item") if isinstance(entry, dict) else None
    if type(number) is not int or not 1 <= number <= len(items) or is_settled(entry):
        return None
    item = items[number - 1]
    return item if isinstance(item, dict) and item.get("type") == "dependency" else None


def is_settled(entry: dict) -> bool:
    return str(entry.get("status") or "").strip().lower() in ("", "settled")


def asked(batch: dict) -> bool:
    return REQUIRED and not any(blocking(i) for i in batch.get("items") or [])


def problems(out: Path, state: dict, batch: dict, transport) -> list[str]:
    """Only a round that would approve is asked: a held one already says what is wrong."""
    if not asked(batch):
        return []
    given = batch.get("relies_on")
    if not isinstance(given, list):
        return ["this round would approve the code. Add " + ASK]
    found = []
    for number, entry in enumerate(given, 1):
        label = f"relies_on {number}"
        if not (isinstance(entry, dict) and str(entry.get("fact") or "").strip()):
            found.append(f"{label}: needs a fact")
        elif awaited(entry, batch["items"]):
            continue  # its hold refuses approval until that merge request is merged
        elif unverifiable(entry, batch["items"]):
            continue  # listed as not checked; incomplete when it covers a stated requirement
        elif not is_settled(entry):
            found.append(f"{label} \"{str(entry['fact'])[:80]}\": it is open, so the change cannot be approved as it "
                         "stands. File the item that raises it: a finding with blocks: true, a dependency, or a "
                         '"not verifiable here" finding, and for the last two give its number here as "item": N.')
        else:
            quote, at = _plain(str(entry.get("quote") or "")), str(entry.get("at") or "")
            wrong = ("it needs a location and a quote of at least 6 characters" if not at.strip() or len(quote) < 6
                     else _check(out, state, at, quote, transport))
            if wrong:
                found.append(f"{label} \"{str(entry['fact'])[:80]}\": {wrong}. Copy the words from a file or the "
                             'description you read; if nothing settles the fact, set "status": "open" and raise the '
                             "item.")
    return found
