"""Publish every authorized write for one merge request in a single command.

    publish.py --input ROUND [--token-env NAME | --glab] [--dry-run]

ROUND (several merge requests go in "rounds": [ROUND, ...]):
    {"snapshot": "DIR", "grant": {"operations": [...], "source": "<the user's words>"},
     "items": [...], "unread": [...], "conditions_met": [...], "operations": [
       {"kind": "inline-discussion", "item": 1},
       {"kind": "top-level-note", "summary": true},
       {"kind": "reply", "thread": "T3", "body": "..."},
       {"kind": "resolve", "thread": "T3", "reason": "...", "at": "path:line", "quote": "..."},
       {"kind": "approve"}]}

"items" are typed as in reviewlib/verdict.py; the code verdict, eligibility and
holds are computed from them and printed first. An inline-discussion or a reply
about an open finding names its item; a summary may add {fixed, notes}. Approve
is refused unless the computed result allows it.

"line" is the new-side line; use "old_line" for a removed line. Authority comes
only from the user, recorded as a grant here or already in the ledger. The
script reads the live head, mergeability and existing comments itself, computes
diff positions, skips what is already there, and records every outcome.
"""
from __future__ import annotations

import argparse
import ast
import collections
import copy
import difflib
import functools
import hashlib
import itertools
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

import validate_publication as guard
from reviewlib import basis, snapshot
from reviewlib import verdict as rules
from reviewlib.gitlab import TransportError, _netloc, connect
from reviewlib.models import (LockedError, ValidationError, atomic_write_json, file_lock, load_json)

MARKER = re.compile(r"<!-- merge-sentinel:fp=([0-9a-f]{8,64}) -->")
SIGNED = re.compile(r"Merge Sentinel · evidence-led review · head ([0-9a-f]{8})")
AROUND = 2  # lines either side that must also stand for a finding's place to count as unchanged
MAX_PAIRS = 30_000_000  # line pairs the searches of one comparison may visit: a few seconds
QUESTION = re.compile(r"\A\s*\*\*Question: ")  # finding_body's first line for a question
HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
SEVERITIES = ("Blocker", "Critical", "High", "Medium", "Low", "Question")
FIELDS = ("title", "issue", "why", "fix")


def _text(value: object) -> str:
    return " ".join(str(value or "").split())


def finding_body(item: dict) -> str:
    """The one shape every developer reads; the reviewer writes only the words."""
    severity = _text(item.get("severity")).capitalize()
    missing = [f for f in FIELDS if not _text(item.get(f))]
    if severity not in SEVERITIES or missing:
        raise ValidationError(f"a finding needs severity ({'/'.join(SEVERITIES)}) and {', '.join(FIELDS)}; "
                              f"missing or wrong: {', '.join(missing) or 'severity'}")
    return (f"**{severity}: {_text(item['title'])}**\n\n**Issue:** {str(item['issue']).strip()}\n\n"
            f"**Why:** {str(item['why']).strip()}\n\n**Fix:** {str(item['fix']).strip()}"
            + (f"\n\n**Follow-up, not blocking:** {item['_follow_up']}" if item.get("_follow_up") else ""))


def _from_item(operation: dict, items: list | None) -> dict:
    """An operation that raises item N takes its words from that item, so they are written once."""
    if items is None:
        raise ValidationError('"item" needs the round\'s typed "items"')
    number = operation.get("item")
    if not isinstance(number, int) or not 1 <= number <= len(items):
        raise ValidationError(f"item {number} does not exist; items are numbered from 1")
    source = items[number - 1]
    if source.get("type") not in ("defect", "question"):
        raise ValidationError(f"item {number} is a {source.get('type')}: only a defect or a question opens a thread; "
                              "holds and advisories go in the summary note")
    merged = {k: source[k] for k in ("path", "line", "old_line", "distinct") if k in source}
    merged.update(operation)
    merged.update({k: source[k] for k in FIELDS})
    merged["severity"] = source.get("severity") if source["type"] == "defect" else "Question"
    merged["_follow_up"] = _text(source["not_blocking_because"]) if rules.is_follow_up(source) else ""
    return merged


APPROVALS_LEFT = re.compile(r"\d+ approvals? still needed")


CLAIM = re.compile(r"\b(?:(?:ready|safe|good|fine|ok) (?:to|for) merg\w*|can (?:now )?be merged|lgtm|"
                   r"approv(?:ed|ing) (?:this|the (?:change|merge request|mr)))\b", re.I)


def contradiction(text: str, result: dict) -> str:
    """Words in free text that say more than the computed result does."""
    if result.get("ready_to_merge"):
        return ""
    for found in CLAIM.finditer(text):
        if not re.search(r"(?:\bnot|n't|\bnever|\bbefore|\bonce|\bafter|\bwhen|\buntil)\b[^.;\n]{0,30}$",
                         text[:found.start()], re.I):
            return found.group(0)
    return ""


def _refusal(result: dict) -> tuple[str, str]:
    """Why the computed result refuses approval: in full, and in words fit for the merge request."""
    if result["approve_allowed"]:
        return "", ""
    verdict, blockers = result["code_verdict"], result["approve_blockers"]
    public = [] if verdict == "approve" else [f"code verdict is {verdict}"]
    for reason in blockers:
        if reason == result.get("gate_gap"):
            reason = rules.public_gap(reason)
        elif reason.startswith("review-only:"):
            reason = "this reviewer only reviews"
        public.append(reason)
    return "; ".join([f"approve refused: code verdict is {verdict}"] + blockers), "; ".join(public)


def _approves_too(batch: dict) -> bool:
    """Whether the batch asks for approval together with other writes."""
    items = batch.get("operations")
    return isinstance(items, list) and len({op.get("kind") == "approve" for op in items}) == 2


def _without_approval(batch: dict, reason: str, public: str) -> dict:
    """The review is still delivered when its approval is refused; the note says so."""
    return dict(batch, operations=[op for op in batch["operations"] if op.get("kind") != "approve"],
                _refused=reason, _refused_note=public)


def _refused_by_result(batch: dict) -> dict:
    reason, public = _refusal(batch["_result"]) if batch.get("_result") and _approves_too(batch) else ("", "")
    return _without_approval(batch, reason, public) if reason else batch


def summary_body(summary: object, batch: dict, head: str) -> str:
    """The review note, rendered from the computed result; the reviewer adds only fixed and notes."""
    result = batch.get("_result")
    if not result:
        raise ValidationError('a summary needs the round\'s typed "items"')
    extra = summary if isinstance(summary, dict) else {}
    if not (summary is True or isinstance(summary, dict)):
        raise ValidationError("summary must be true or an object with fixed and notes")
    taken = [k for k in ("merge", "delivery", "holds") if k in extra]
    if taken:
        raise ValidationError(f"summary {', '.join(taken)}: computed from the items; remove them")
    out = [f"**Code review: {result['code_verdict']}** (head {head[:8]})"]
    findings = []
    for item in result["findings"]:
        severity = _text(item.get("severity")).capitalize() if item["type"] == "defect" else "Question"
        line = item.get("line", item.get("old_line"))
        where = f" (`{snapshot.printable(item['path'])}:{line}`)" if item.get("path") and line else ""
        later = f". Follow-up, not blocking: {_text(item['not_blocking_because'])}" if rules.is_follow_up(item) else ""
        findings.append(f"- {severity}: {_text(item['title'])}{where}{later}")
    if findings:
        out.append("**Findings**\n" + "\n".join(findings))
    out.append(f"**Merge: {rules.shown_level(result, 'merge')}**")
    out.append(f"**Delivery: {rules.shown_level(result, 'delivery')}**")
    if result.get("gate_gap"):
        out.append(f"**Readiness is not established:** {rules.public_gap(result['gate_gap'])}. To clear: the policy "
                   'owner puts every gate under "## Merge gates" or "## Delivery gates" as a list item, then review again.')
    if batch.get("_refused_note"):
        out.append(f"**Approval not sent:** {batch['_refused_note']}.")
    approving = any(op.get("kind") == "approve" for op in batch.get("operations") or [])
    holds = [f"- {h['title']}"
             f"{' (before this review' + chr(39) + 's approval)' if approving and APPROVALS_LEFT.fullmatch(h['title']) else ''}"
             f"{'' if h['scope'] == 'merge' else ' (' + h['scope'] + ')'}"
             f"{'' if h['level'] == 'held' else ' [' + h['level'] + ']'}. Why: {h['why']} To clear: {h['clear']}"
             for h in result["holds"]]
    if holds:
        out.append("**Holds**\n" + "\n".join(holds))
    advisories = [f"- {_text(i['title'])}: {_text(i['not_blocking_because'])}" for i in result["advisories"]]
    if advisories:
        out.append("**Not blocking**\n" + "\n".join(advisories))
    fixed = extra.get("fixed") or []
    for item in result["findings"]:
        if any(_names(entry, item.get("title")) for entry in fixed):
            raise ValidationError(f'summary fixed names "{_text(item.get("title"))}", which the items still list; '
                                  "remove it from fixed or from the items; a fixed entry for another finding "
                                  "must be reworded so that it does not hold that title")
    dropped = batch.get("_unchanged") or ()
    unsure = [entry for entry in fixed if any(_names(entry, title) for title in batch.get("_uncompared") or ())]
    withdrawn = [entry for entry in fixed if entry not in unsure and any(_names(entry, title) for title in dropped)]
    said = contradiction("\n".join([_text(v) for v in (extra.get("fixed") or []) + (extra.get("notes") or [])]
                                   + [_text(i["not_blocking_because"]) for i in result["findings"]
                                      if rules.is_follow_up(i)]), result)
    if said:
        raise ValidationError(f'"{said}" contradicts the computed result (not ready to merge); remove it')
    lists = (("Fixed since last review", [entry for entry in fixed if entry not in withdrawn + unsure]),
             ("Not verified as fixed (the flagged lines could not be compared)", unsure),
             ("Withdrawn or not reproduced (the flagged lines are unchanged)", withdrawn),
             ("Not reviewed", batch.get("unread")),
             ("Not read, not blocking", result.get("skipped")),
             ("Notes", extra.get("notes")))
    for label, values in lists:
        if values:
            out.append(f"**{label}**\n" + "\n".join(f"- {_text(v)}" for v in values))
    return "\n\n".join(out)


def summary_identity(summary: object, batch: dict, head: str) -> str:
    """What the reviewer judged. Provider facts change on their own; they must not repost the note."""
    result, extra = batch["_result"], summary if isinstance(summary, dict) else {}
    later = sorted([_text(i["title"]), _text(i["not_blocking_because"])]
                   for i in result["findings"] if rules.is_follow_up(i))
    return json.dumps([head, result["code_verdict"],
                       sorted([str(i.get(k, "")) for k in ("type", "severity", "title", "mr", "path")]
                              for i in batch.get("items") or []),
                       extra.get("fixed"), extra.get("notes"), batch.get("unread")]
                      + ([result["gates"]] if result.get("gates") else [])
                      + ([result["gate_gap"]] if result.get("gate_gap") else [])
                      + (["approval not sent"] if batch.get("_refused_note") else [])
                      + ([{"follow-ups": later}] if later else []), sort_keys=True)


def _title_of(body: str) -> str:
    found = re.match(r"\s*\*\*\w+: (.+?)\*\*", body)
    return _text(found.group(1)).lower() if found else ""


def _names(entry: object, title: object) -> bool:
    title = _text(title).lower()
    return bool(title) and bool(re.search(rf"(?<!\w){re.escape(title)}(?!\w)", _text(entry).lower()))


@functools.lru_cache(maxsize=16)
def _blocks(before: tuple, after: tuple) -> tuple[list, bool]:
    """Matching runs (in before, in after, size) of two versions, and whether all of them were looked for.

    Equal ends are matched as they stand. Between them the runs are found as get_matching_blocks finds
    them, one search at a time: repeated lines make each search quadratic, and there is one per run.
    """
    shorter = min(len(before), len(after))
    start = next((n for n in range(shorter) if before[n] != after[n]), shorter)
    end = next((n for n in range(shorter - start) if before[-1 - n] != after[-1 - n]), shorter - start)
    old, new = before[start:len(before) - end], after[start:len(after) - end]
    runs, times = [(0, 0, start), (len(before) - end, len(after) - end, end)], collections.Counter(new)
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    cost = list(itertools.accumulate((times[line] + 1 for line in old), initial=0))  # of a search, up to a line
    todo, spent = [(0, len(old), 0, len(new))], 0
    while todo:
        alo, ahi, blo, bhi = todo.pop()
        spent += cost[ahi] - cost[alo]
        if spent > MAX_PAIRS:
            return runs, False
        i, j, size = matcher.find_longest_match(alo, ahi, blo, bhi)
        if size:
            runs.append((i + start, j + start, size))
            if alo < i and blo < j:
                todo.append((alo, i, blo, j))
            if i + size < ahi and j + size < bhi:
                todo.append((i + size, ahi, j + size, bhi))
    return runs, True


def _moved(before: list | None, after: list | None, line: int, back: bool = False) -> int | None:
    """Where an unchanged line of one version is in the other; None when it changed or cannot be told."""
    if before is None or after is None:
        return None
    for a, b, size in _blocks(tuple(before), tuple(after))[0]:
        here, there = (b, a) if back else (a, b)
        if here <= line - 1 < here + size:
            return there + line - here
    return None


def _now(read, head: str, note: dict) -> tuple[int | None, bool | None]:
    """A thread's line at this head, and whether it and the lines around it are as when it was raised.

    The line is None when placing it would take too long: it is then not guessed. The second value is None
    when the two versions could not be compared: a removed line, or a file that is unreadable or not there.
    GitLab moves a position along with a push, so the head it was raised at comes from the signature.
    """
    where = note.get("position") or {}
    path, line, then = where.get("new_path"), where.get("new_line"), where.get("head_sha")
    signed = SIGNED.search(note.get("body", ""))
    raised = signed.group(1) if signed else then
    if not line or not then:
        return line or where.get("old_line"), True if raised and head.startswith(raised) else None
    if then != head:
        before, after = read(path, then), read(path, head)
        moved = _moved(before, after, line)
        if moved is None:
            if not before or not after:
                return line, None
            return (line, False) if _blocks(tuple(before), tuple(after))[1] else (None, None)
        line = moved
    if head.startswith(raised):
        return line, True
    before, after = read(path, raised), read(path, head)
    origin = _moved(before, after, line, back=True)
    if origin is None:
        return line, False if before and after and _blocks(tuple(before), tuple(after))[1] else None
    return line, (before[max(0, origin - 1 - AROUND):origin + AROUND]
                  == after[max(0, line - 1 - AROUND):line + AROUND])


def _reader(transport, project: str):
    """The lines of a file at a revision, None when it cannot be read."""
    @functools.lru_cache(maxsize=None)
    def read(path: str, ref: str) -> list | None:
        text = snapshot._raw_file(transport, project, path, ref)
        return None if text is None else snapshot.lines_of(text)
    return read


def _already_raised(request: dict, open_threads: list, lost: set = frozenset()) -> str:
    """The open thread that already covers this place or this title, whatever its wording.

    A thread in `lost` could not be placed, so it may be anywhere in its file.
    """
    position = request["position"]
    for thread_id, path, line, title in open_threads:
        if path != position["new_path"]:
            continue
        here = position.get("new_line") or position.get("old_line")
        if ((title and title == _title_of(request["body"])) or thread_id in lost
                or (line and here and abs(line - here) <= 2)):
            return thread_id
    return ""


def _author(note: dict) -> object:
    return (note.get("author") or {}).get("username")


def _may_resolve(out: Path, request: dict, notes: list, items: list, me: str, at: int | None = None,
                 apart: set = frozenset(), lost: bool = False) -> None:
    """Resolving hides a thread: it must be the thread that was read, about nothing the review still lists."""
    states = [n.get("resolved") for n in notes if n.get("resolvable")]
    if not notes or (states and all(states)):
        return
    raw = json.loads((out / "raw" / "discussions.json").read_text(encoding="utf-8"))
    seen = {(n.get("id"), n.get("body"))
            for d in raw if str(d.get("id")) == request["thread"] for n in d.get("notes") or []}
    if any(_author(n) != me and not n.get("system") and (n.get("id"), n.get("body")) not in seen for n in notes):
        raise ValidationError(f"{request['label']} refused: the thread has a newer reply than the snapshot saw; "
                              "take the snapshot again and answer it")
    first = notes[0]
    where, title = first.get("position") or {}, _title_of(first.get("body", ""))
    at = at or where.get("new_line") or where.get("old_line")
    for number, item in enumerate(items, 1):
        if item.get("type") not in ("defect", "question"):
            continue
        line = item.get("line", item.get("old_line"))
        near = (_author(first) == me and item.get("path") == where.get("new_path")
                and (lost or isinstance(line, int) and at and abs(at - line) <= 2)
                and not (item.get("distinct") or number in apart))
        same = title and title == _text(item.get("title")).lower()
        if near or same:
            raise ValidationError(f"{request['label']} refused: item {number} is this thread's finding, still "
                                  "listed as open; remove this resolve and leave the thread open, or reply on it"
                                  + ("" if same else '; if it is a different problem, set "distinct": true on it')
                                  + (" (the thread's line could not be placed in a file this large, so any item on "
                                     "that file may be it)" if lost and not same else ""))


def _raised(read, head: str, state: dict, note: dict):
    """The thread's file as it was raised: (lines, flagged line, lines either side that are also old).

    None when no line is flagged: a removed line or a whole-file comment. The lines are None when that
    version cannot be told. GitLab moves a position along with a push, so a thread without our signature
    that stands at this head may have been moved here: only the flagged line itself is then known to be old.
    """
    where = note.get("position") or {}
    path, line, then = where.get("new_path"), where.get("new_line"), where.get("head_sha")
    if not line or not then:
        return None
    signed = SIGNED.search(note.get("body", ""))
    raised = signed.group(1) if signed else then
    before = read(path, raised) or next((read(f["old_path"], raised) for f in state["files"]
                                         if f["path"] == path and f["old_path"] != path), None)
    if before and not then.startswith(raised):
        moved = read(path, then)
        line = _moved(before, moved, line, back=True) if moved and _blocks(tuple(before), tuple(moved))[1] else None
    if not before or not line or line > len(before):
        return None, 0, 0
    return before, line, 0 if not signed and head.startswith(raised) else AROUND


def _squash(lines: list) -> str:
    return "".join("".join(lines).split())


def _runs(lines: list, code: str):
    """First and last number of each run of whole lines that reads as code, spacing and line breaks aside."""
    for first in range(1, len(lines) + 1):
        run, last = "", first - 1
        while last < len(lines) and len(run) < len(code):
            run, last = run + _squash([lines[last]]), last + 1
        if code and run == code:
            yield first, last


def _was_there(was: tuple, quoted: list) -> bool:
    """Whether the quoted lines already covered, or sat beside, the flagged line: they then show no fix.

    Spacing and line breaks are ignored, so re-indenting, re-wrapping, moving or renaming code does not
    make it a change. Anything else that differs, a comment mark or a letter's case included, does.
    """
    before, at, spread = was
    return any(first <= at <= last or at - spread <= first and last <= at + spread
               for first, last in _runs(before, _squash(quoted)))


def _held(lines: list) -> dict:
    """{line a Python statement starts on: the first lines of the statements holding it, outermost first}."""
    try:
        tree = ast.parse("\n".join(lines) + "\n")
    except (SyntaxError, ValueError):
        return {}
    held, todo = {}, [(tree, [])]
    while todo:
        node, above = todo.pop()
        if isinstance(node, (ast.stmt, ast.excepthandler)):
            held.setdefault(node.lineno, above)
            above = above + [_squash([lines[node.lineno - 1]])]
        todo += [(child, above) for child in ast.iter_child_nodes(node)]
    return held


def _dedented(was: tuple, lines: list) -> list:
    """Where the flagged Python statement now stands, after the same line, outside a block that held it.

    Indentation is meaning in Python, so this is a change that ignoring spacing would hide. Every copy of the
    line must have left the block; a file that does not parse, or a line that starts no statement, shows nothing.
    """
    before, at, _ = was
    code = _squash(before[at - 1:at])
    old = _held(before).get(at)
    copies = [n for n, line in enumerate(lines, 1) if _squash([line]) == code]
    if not old or not copies:
        return []
    now = _held(lines)
    if any(n not in now or len(now[n]) >= len(old) or now[n] != old[:len(now[n])] for n in copies):
        return []

    def previous(text: list, number: int) -> str:
        return next((_squash([line]) for line in reversed(text[:number - 1]) if line.strip()), "")

    return [n for n in copies if previous(lines, n) == previous(before, at)]


def _left(out: Path, state: dict, transport, read, head: str, was) -> bool:
    """Whether the flagged code of a removed file may live on in a file the change still has."""
    if not was:
        return False
    before, at, spread = was
    if before is None:
        return True
    code = alone = _squash(before[at - 1:at])
    if len(code) < 20:  # a short line is common: look for it with its neighbours, or newly added elsewhere
        code = _squash(before[max(0, at - 2):at + 1])
    for entry in state["files"]:
        if entry["kind"] == "deleted" or entry["why"] == "binary":
            continue
        lines = read(entry["path"], head)
        if lines is None or code in _squash(lines):
            return True
        if code != alone and len(alone) >= 12:
            added = positions(snapshot.diff_text(out, entry))[0]
            if any(old is None and n <= len(lines) and _squash([lines[n - 1]]) == alone for n, old in added.items()):
                return True
    return False


def _unchanged_since(was: tuple, state: dict, path: str, name: str, lines: list, read, head: str, ref: str):
    """Whether a run of the quoted file's lines says nothing new, when the flagged line still stands.

    The flagged line is then no fix by itself, so the words that close the thread must have come after it.
    None when the flagged line is gone or changed: the quote is then judged by its place alone.
    """
    before, at, _ = was
    code = _squash(before[at - 1:at])
    homes = {path} | {f["path"] for f in state["files"] if f["old_path"] == path}
    texts = {home: lines if home == name else read(home, head) for home in homes}
    if not any(texts.values()):  # moved to a file the listing does not tie to it
        texts[name] = lines
    if not any(text is None or any(_runs(text, code)) for text in texts.values()):
        return None
    names = [name] + [f["old_path"] for f in state["files"] if f["path"] == name and f["old_path"] != name]
    then = [read(n, ref) for n in names if n != path]
    known = [_squash(text) for text in [before] + then if text]
    return lambda quoted: None in then or any(_squash(quoted) in text for text in known)


def _resolution(out: Path, state: dict, request: dict, notes: list, transport, me: str, read, head: str) -> None:
    """A thread is closed on words that can be read, not on a claim.

    Only a question may close on words that are not code. Every other thread may state a defect, so it
    closes on the code at the reviewed head, or because the file it was raised on has since been removed.
    """
    if notes and all(n.get("resolved") for n in notes if n.get("resolvable")):
        return  # nothing left to close
    at, quote = request["at"], basis._plain(request["quote"])

    def refuse(why: str):
        raise ValidationError(f"{request['label']} refused: {why}")

    if not notes:
        refuse("this thread is not among the merge request's discussions now; take the snapshot again")
    first = notes[0]
    where = first.get("position") or {}
    path = where.get("new_path")
    question = QUESTION.match(str(first.get("body", "")))
    kind, name = basis.located(state, at)[:2]
    was = None if question else _raised(read, head, state, first)
    signed = SIGNED.search(str(first.get("body", "")))
    raised = signed.group(1) if signed else where.get("head_sha")
    if not question and signed and head.startswith(raised):
        refuse("this thread was raised on this same commit, so nothing has been fixed since; reply and leave the "
               "thread open")
    if not question and path:  # nothing needs quoting: the listing shows the file is gone
        if (raised and read(path, raised)  # it was there when the thread was raised, and is not renamed
                and not any(f["old_path"] == path and f["path"] != path for f in state["files"])
                and snapshot._raw_file(transport, state["project"], path, head) is snapshot.ABSENT
                # with no line to trace, only a listed deletion tells removal from a rename of an added file
                and (was or any(f["path"] == path and f["kind"] == "deleted" for f in state["files"]))
                and not _left(out, state, transport, read, head, was)):
            return
    if not at or len(quote) < 6:
        refuse('give "at" and "quote": path:line at the reviewed head and words from there that show the failure '
               "can no longer happen (for a question, the reply that answers it may be quoted from thread T<n>)")
    if question and kind == "thread":  # an answer is someone else's reply, never the question or a header
        asked, bare = basis._plain(str(first.get("body", ""))), quote.rstrip(" .!?;:,")
        echoes = {part.strip(" .!?;:,") for part in re.split(r"(?<=[.!?:])\s+", asked)}
        for n in notes[1:]:
            said = basis._plain(re.sub(r"(?m)^\s*>.*$", "", str(n.get("body", ""))))
            echo = said.strip(" .!?;:,") in echoes and (len(said.split()) > 2 or said.rstrip().endswith("?"))
            if (not n.get("system") and _author(n) != me and quote in said and not echo
                    and (quote not in asked or said.rstrip(" .!?;:,") == bare)):
                return
        refuse("no reply from someone else in this thread contains that quote")
    if not question and kind != "head":
        refuse("this thread states a defect, so it is closed only on the code at the reviewed head (path:line), "
               "not on a reply, a description or the old version; if you cannot quote it, reply and leave "
               "the thread open")
    wrong = basis._check(out, state, at, quote, transport)
    if wrong:
        refuse(wrong)
    if was and kind == "head":
        if was[0] is None:
            refuse("the version this thread was raised on cannot be read, so its old lines cannot be told "
                   "from a fix; reply and leave the thread open")
        else:
            lines = snapshot.lines_of(snapshot.file_text(out, name, "head", transport))
            line, last = basis.located(state, at)[2:]
            spans = [(n, basis._end(lines, n, quote)) for n in basis._places(dict(enumerate(lines, 1)), quote)
                     if not line or line - basis.NEAR <= n <= last + basis.NEAR]
            flagged = list(_runs(lines, _squash(was[0][was[1] - 1:was[1]])))  # the flagged line still at the head
            same = name == path or any(f["path"] == name and f["old_path"] == path for f in state["files"])
            moved_out = _dedented(was, lines) if same and name.endswith(".py") else []
            # an unsigned thread at this head may have been moved here: nothing tells what is newer than it
            stale = (_unchanged_since(was, state, path, name, lines, read, head, raised)
                     if was[2] and not moved_out else None)

            def old(first: int, end: int) -> bool:
                if any(first <= n <= end for n in moved_out):
                    return False
                return _was_there(was, lines[first - 1:end]) or any(a <= end and first <= b for a, b in flagged)

            if not any(old(*span) for span in spans):
                if stale and any(stale(lines[a - 1:b]) for a, b in spans):
                    refuse("the line the thread was raised on is still there, and the quoted words are not new since "
                           "then; quote what was added to stop the failure (with the line above it, if the same words "
                           "were already elsewhere), or reply and leave the thread open")
                return
            refuse("the quote takes in the lines the thread was raised on, and their words have not changed; quote "
                   "only what now stops the failure, or reply and leave the thread open")


def _digest(*parts: object) -> str:
    return hashlib.sha256("\0".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:24]


def positions(diff: str) -> tuple[dict[int, int | None], dict[int, int | None]]:
    """Commentable lines: new line -> old line (None if added), and the reverse for removals."""
    new_lines: dict[int, int | None] = {}
    old_lines: dict[int, int | None] = {}
    old = new = 0
    for line in diff.split("\n"):
        found = HUNK.match(line)
        if found:
            old, new = int(found.group(1)), int(found.group(2))
        elif not old and not new:
            continue
        elif line.startswith("+"):
            new_lines[new] = None
            new += 1
        elif line.startswith("-"):
            old_lines[old] = None
            old += 1
        elif line.startswith(" "):
            new_lines[new], old_lines[old] = old, new
            old, new = old + 1, new + 1
    return new_lines, old_lines


def _ranges(lines) -> str:
    out: list[list[int]] = []
    for n in sorted(lines):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out) or "none"


def _position(out: Path, state: dict, item: dict) -> dict:
    wanted = item.get("path")
    entry = next((f for f in state["files"] if wanted in (f["path"], f["old_path"])), None)
    if entry is None:
        raise ValidationError(f"{wanted} is not a changed file")
    new_lines, old_lines = positions(snapshot.diff_text(out, entry))
    position = {"position_type": "text", "old_path": entry["old_path"], "new_path": entry["path"]}
    position.update({k: state["refs"][k] for k in ("base_sha", "start_sha", "head_sha")})
    if "old_line" in item:
        line = item["old_line"]
        if line not in old_lines:
            raise ValidationError(f"{wanted}: old line {line} is not in the diff; old lines: {_ranges(old_lines)}")
        position["old_line"] = line
        if old_lines[line] is not None:
            position["new_line"] = old_lines[line]
    else:
        line = item.get("line")
        if line not in new_lines:
            raise ValidationError(f"{wanted}: line {line} is not in the diff; new lines: {_ranges(new_lines)}")
        position["new_line"] = line
        if new_lines[line] is not None:
            position["old_line"] = new_lines[line]
    return position


def _mergeability(info: dict) -> str:
    """Whether an approval may be sent: not_approved is the one hold the approval itself clears."""
    level, status = rules.merge_status(info)
    if info.get("has_conflicts"):
        return "blocked"
    if level == "eligible" or status == "not_approved":
        return "mergeable"
    return "indeterminate" if level == "unknown" else "blocked"


def plan(out: Path, state: dict, batch: dict) -> list[dict]:
    """Turn the batch into requests with keys, fingerprints and positions."""
    items = batch.get("operations")
    if not isinstance(items, list) or not items:
        raise ValidationError("operations must be a non-empty list")
    threads = {f"T{t['number']}": t["id"] for t in state["threads"]}
    threads.update({t["id"]: t["id"] for t in state["threads"]})
    planned = []
    typed, result = batch.get("items"), batch.get("_result")
    for item in items:
        kind = item.get("kind")
        if kind not in guard.OPERATIONS:
            raise ValidationError(f"unsupported kind: {kind}")
        if "item" in item:
            item = _from_item(item, typed)
        elif typed is not None and kind == "inline-discussion":
            raise ValidationError('an inline-discussion raises one of the items: give "item": N')
        elif typed is not None and kind == "top-level-note" and "summary" not in item:
            raise ValidationError('the note is the summary: use "summary": true, with your words in "notes"')
        if kind == "approve":
            if not result:
                raise ValidationError('approve needs the round\'s typed "items"')
            if not result["approve_allowed"]:
                raise ValidationError(_refusal(result)[0])
        body = item.get("body", "")
        if kind == "inline-discussion":
            body = finding_body(item)
        elif kind == "reply" and "issue" in item:
            body = finding_body(item)
        elif kind == "top-level-note" and "summary" in item:
            body = summary_body(item["summary"], batch, state["refs"]["head_sha"])
        said = result and "summary" not in item and contradiction(body, result)
        if said:
            raise ValidationError(f'"{said}" contradicts the computed result (not ready to merge); remove it')
        request = {"kind": kind, "body": body, "thread": "", "position": None,
                   "at": str(item.get("at") or "").strip(), "quote": str(item.get("quote") or ""),
                   "distinct": bool(item.get("distinct")),
                   "summary": kind == "top-level-note" and "summary" in item, "said": item.get("summary")}
        reason = _text(item.get("reason"))
        if kind == "resolve" and not reason:
            raise ValidationError('resolve needs "reason": what settles the thread')
        if kind in ("reply", "resolve", "reopen"):
            request["thread"] = threads.get(str(item.get("thread")))
            if not request["thread"]:
                raise ValidationError(f"unknown thread: {item.get('thread')}")
        if kind in ("top-level-note", "reply", "inline-discussion") and not request["body"].strip():
            raise ValidationError(f"{kind} needs a body")
        if kind == "inline-discussion":
            request["position"] = _position(out, state, item)
        anchor = request["thread"] or item.get("path", "")
        words = " ".join(request["body"].split()).lower()
        if request["summary"]:
            words = summary_identity(item["summary"], batch, state["refs"]["head_sha"])
        given = str(item.get("finding_fingerprint") or "")
        if given and not re.fullmatch(r"[0-9a-f]{8,64}", given):
            given = _digest(given)  # the marker read back from the remote is hex
        request["fingerprint"] = given or (_digest(anchor, words) if request["body"] else "")
        request["key"] = _digest(state["project"], state["iid"], state["refs"]["head_sha"], kind, anchor,
                                 request["fingerprint"])
        opposite = {"resolve": "reopen", "reopen": "resolve"}.get(kind)
        request["undoes"] = opposite and _digest(state["project"], state["iid"], state["refs"]["head_sha"],
                                                 opposite, anchor, "")
        request["label"] = kind + (f" {item.get('path')}:{item.get('line', item.get('old_line'))}"
                                   if kind == "inline-discussion" else f" {item.get('thread', '')}".rstrip())
        if kind == "resolve":
            request["label"] += f" ({reason})"
        guard.no_quick_action(request["label"], request["body"])
        planned.append(request)
    # a planned thread does not count as shown: it may be skipped beside another open thread
    hidden = [str(n) for n, item in enumerate(typed or [], 1) if rules.is_follow_up(item)]
    if hidden and not any(request["summary"] for request in planned):
        raise ValidationError(f"item {', '.join(hidden)}: blocks is false, so the merge request must show it as a "
                              'follow-up. Add {"kind": "top-level-note", "summary": true}, or remove blocks')
    return planned


def _write(transport, base: str, request: dict, head: str) -> str:
    kind, body = request["kind"], request["body"]
    if body:
        if "Merge Sentinel ·" not in body:
            body += f"\n\n— Merge Sentinel · evidence-led review · head {head[:8]}"
        body += f"\n<!-- merge-sentinel:fp={request['fingerprint']} -->"
    thread = urllib.parse.quote(request["thread"], safe="")
    if kind == "top-level-note":
        return str(transport.send("POST", base + "/notes", {"body": body})["id"])
    if kind == "inline-discussion":
        made = transport.send("POST", base + "/discussions", {"body": body, "position": request["position"]})
        return str(made["id"])
    if kind == "reply":
        return str(transport.send("POST", f"{base}/discussions/{thread}/notes", {"body": body})["id"])
    if kind in ("resolve", "reopen"):
        flag = "true" if kind == "resolve" else "false"
        transport.send("PUT", f"{base}/discussions/{thread}?resolved={flag}")
        return request["thread"]
    transport.send("POST", base + "/approve", {"sha": head})
    return "approval"


def _record(ledger_path: Path, key: str, state: str, remote_id: str = "", error: str = "",
            undoes: str | None = None) -> None:
    result = {"idempotency_key": key, "state": state, "last_error": error}
    if remote_id:
        result["remote_object_id"] = remote_id
    with file_lock(ledger_path):
        ledger = guard._load_ledger(ledger_path)
        guard.record({"schema_version": 1, "results": [result]}, ledger)
        if state == "confirmed" and undoes:
            ledger["operations"].pop(undoes, None)  # so the same resolve can be sent again later
        atomic_write_json(ledger_path, ledger)


def _already_applied(transport, base: str, request: dict, found: dict, me: str) -> str:
    """The remote id of this write if the remote shows it happened, else ""."""
    kind = request["kind"]
    if request["fingerprint"]:
        return found.get(request["fingerprint"], "")
    if kind in ("resolve", "reopen"):
        for discussion in transport.pages(base + "/discussions"):
            if str(discussion.get("id")) == request["thread"]:
                states = [n.get("resolved") for n in discussion.get("notes") or [] if n.get("resolvable")]
                done = bool(states) and all(bool(s) == (kind == "resolve") for s in states)
                return request["thread"] if done else ""
    if kind == "approve":
        by = transport.get_json(base + "/approvals").get("approved_by") or []
        return "approval" if any((a.get("user") or {}).get("username") == me for a in by) else ""
    return ""


def _settle(transport, base: str, ledger: dict, planned: list, found: dict, me: str) -> None:
    """Resolve earlier unconfirmed writes from what the remote shows.

    Writes this script reserved belong to a finished run (the publish lock is
    held), so absence means they can be sent again. A reservation made for a
    connector write may still be in flight: it is only ever confirmed here.
    """
    for request in planned:
        entry = ledger["operations"].get(request["key"])
        if not entry or entry["state"] not in ("intended", "attempted", "uncertain"):
            continue
        seen = _already_applied(transport, base, request, found, me)
        if seen or entry.get("via") == "publish":
            result = {"idempotency_key": request["key"], "state": "confirmed" if seen else "failed",
                      "remote_object_id": seen}
            guard.record({"schema_version": 1, "results": [result]}, ledger)
            if seen and request.get("undoes"):
                ledger["operations"].pop(request["undoes"], None)


def _grant(state: dict, given: dict, ledger: dict) -> dict | None:
    """Record the authority the user gave for this merge request.

    The scope of a revoked grant stays revoked, however its source is worded; that grant is returned.
    """
    if not isinstance(given, dict):
        raise ValidationError("grant must be an object with operations and source")
    scope = {k: given[k] for k in ("operations", "source", "conditions", "head_sha") if k in given}
    grant_id = "g" + _digest(state["project"], state["iid"], json.dumps(scope, sort_keys=True))
    checked = {}  # a malformed grant is refused before it is compared
    guard.add_grant(dict(scope, schema_version=1, grant_id=grant_id, repository=state["project"],
                         merge_requests=[state["iid"]]), checked)
    new = checked["grants"][grant_id]
    for old in ledger.get("grants", {}).values():
        if (old["revoked"] and old["repository"] == new["repository"]
                and set(new["merge_requests"]) <= set(old["merge_requests"])
                and set(new["operations"]) == set(old["operations"])
                and set(new.get("conditions", [])) == set(old.get("conditions", []))
                and new.get("head_sha") == old.get("head_sha")):
            return old
    ledger.setdefault("grants", {})[grant_id] = new
    return None


def _approval_unavailable(state: dict, info: dict, batch: dict, ledger: dict) -> tuple[str, str]:
    """Why the grant or the provider does not allow the approval now: in full, and for the note."""
    if _mergeability(info) != "mergeable":
        why = "GitLab does not report the merge request as mergeable"
        return f"approve refused: {why}", why
    asked = {"target": {"repository": state["project"], "merge_request": state["iid"]},
             "remote": {"head_sha": state["refs"]["head_sha"]}, "conditions_met": batch.get("conditions_met", [])}
    trial = copy.deepcopy(ledger)  # the grant given now is recorded with the writes, not here
    revoked = _grant(state, batch["grant"], trial) if "grant" in batch else None
    try:
        guard._authorize(asked, trial, "approve")
    except ValidationError as error:
        known = revoked and "approve" in revoked["operations"]
        return (f"approve refused: {error}" + (". A grant of the same scope was revoked" if known else ""),
                "the user has not authorized it")
    return "", ""


def _judge_approval(transport, base: str, state: dict, info: dict, batch: dict, ledger: dict, me: str) -> tuple:
    """(batch, lines): an approval that is refused is left out, and the rest of the review is still sent."""
    if not _approves_too(batch):
        return batch, []
    judged = _refused_by_result(batch)
    reason, public = judged.get("_refused", ""), judged.get("_refused_note", "")
    by_result = bool(reason)
    if not by_result:
        reason, public = _approval_unavailable(state, info, batch, ledger)
    if not reason:
        return batch, []
    key = _digest(state["project"], state["iid"], state["refs"]["head_sha"], "approve", "", "")
    stands = key in ledger["operations"] and _already_applied(
        transport, base, {"kind": "approve", "fingerprint": ""}, {}, me)
    if stands and not by_result:  # nothing is refused: it was sent before the merge facts changed
        return _without_approval(batch, "", ""), ["skipped approve: already-confirmed"]
    if stands:
        public += ". The approval sent earlier for this commit still stands; a person must withdraw it"
    return _without_approval(batch, reason, public), [reason + (". The approval sent earlier still stands" if stands
                                                                else "") + ". The other writes are reported below"]


def with_result(transport, out: Path, batch: dict) -> dict:
    """The round with its computed result; a verdict the reviewer typed must agree with it."""
    if batch.get("items") is None:
        return batch
    if "_result" not in batch:
        results, problems = rules.evaluate([dict(batch, snapshot=str(out))], lambda state: transport)
        if problems:
            raise ValidationError("\n".join(problems))
        batch = dict(batch, _result=results[0])
    computed = batch["_result"]["code_verdict"]
    given = batch.get("code_verdict")
    if given and given != computed:
        raise ValidationError(f"code_verdict {given!r} is not what the items give ({computed!r}); remove it")
    return batch


def publish(transport, out: Path, ledger_path: Path, batch: dict, dry_run: bool = False,
            after_failure: bool = False) -> tuple[list[str], int]:
    """One publisher at a time: a second run would take live reservations for abandoned ones."""
    running = ledger_path.with_name(ledger_path.name + ".publish")
    with file_lock(running):
        lock = running.with_name(running.name + ".lock")
        return _publish(transport, out, ledger_path, batch, dry_run, lock, after_failure)


def _publish(transport, out, ledger_path, batch, dry_run, run_lock, after_failure) -> tuple[list[str], int]:
    state = snapshot.load(out)
    if state["mode"] != "gitlab":
        raise ValidationError("publishing needs a merge request snapshot")
    base = f"projects/{urllib.parse.quote(state['project'], safe='')}/merge_requests/{state['iid']}"
    batch = with_result(transport, out, batch)
    info = transport.get_json(base)
    refs = info.get("diff_refs") or {}
    head = state["refs"]["head_sha"]
    if refs.get("head_sha") != head:
        raise ValidationError(f"stale head: reviewed {head[:12]}, live {str(refs.get('head_sha'))[:12]}; "
                              "take the snapshot again and review what changed")
    moved = snapshot.policy_moved(transport, state, info.get("target_branch", ""))
    if moved:
        raise ValidationError(f"{moved}; take the snapshot again and judge the change by the policy it prints")
    me = transport.get_json("user").get("username")
    if not me:
        raise ValidationError("cannot tell which account is writing: the provider gave no user name")
    found: dict[str, str] = {}
    settled: dict[str, str] = {}  # fingerprints whose thread was resolved
    mine: list = []  # this reviewer's inline threads: (thread id, first note)
    summaries: list = []  # this reviewer's review notes: (note id, fingerprints)
    live: dict[str, list] = {}
    for discussion in transport.pages(base + "/discussions"):
        notes = live[str(discussion.get("id"))] = discussion.get("notes") or []
        first = (notes or [{}])[0]
        where = first.get("position") or {}
        if where and _author(first) == me and MARKER.search(first.get("body", "")):
            mine.append((str(discussion.get("id")), first))
        for note in [n for n in notes if _author(n) == me]:  # a marker anyone else wrote proves nothing
            marks = MARKER.findall(note.get("body", ""))
            if note.get("resolved"):
                settled.update({mark: str(discussion.get("id")) for mark in marks})
            for mark in marks:
                found[mark] = str(discussion.get("id") if note.get("position") else note.get("id"))
            if str(note.get("body", "")).startswith("**Code review:"):
                summaries.append((note.get("id"), marks))
    read = _reader(transport, state["project"])
    now = {ident: _now(read, head, first) for ident, first in mine}
    titles = [(_title_of(first.get("body", "")), now[ident][1]) for ident, first in mine]
    lost = {ident for ident, first in mine if now[ident][0] is None and first["position"].get("new_line")}
    batch = dict(batch, _unchanged={t for t, intact in titles if intact} - {t for t, intact in titles if not intact},
                 _uncompared={t for t, intact in titles if intact is None})
    open_threads = [(ident, first["position"].get("new_path"), now[ident][0], _title_of(first.get("body", "")))
                    for ident, first in mine if not first.get("resolved")]
    batch, lines = _judge_approval(transport, base, state, info, batch, guard._load_ledger(ledger_path), me)
    refused = 2 if batch.get("_refused") else 0
    planned = plan(out, state, batch)
    apart = {op.get("item") for op in batch["operations"] if op.get("distinct")}
    for request in planned:
        if request["kind"] == "resolve":
            _may_resolve(out, request, live.get(request["thread"]) or [], batch.get("items") or [], me,
                         now.get(request["thread"], (None,))[0], apart, request["thread"] in lost)
            notes = live.get(request["thread"]) or []
            _resolution(out, state, request, notes, transport, me, read, head)

    pending = []
    with file_lock(ledger_path):
        ledger = guard._load_ledger(ledger_path)
        revoked = _grant(state, batch["grant"], ledger) if "grant" in batch else None
        newest = max(summaries, key=lambda s: s[0])[1] if summaries else None
        for request in planned:
            # Only the newest own summary counts as already said: after A then B, A is news again.
            if request["summary"] and newest is not None and request["fingerprint"] not in newest:
                found.pop(request["fingerprint"], None)
                if ledger["operations"].get(request["key"], {}).get("state") == "confirmed":
                    del ledger["operations"][request["key"]]
        _settle(transport, base, ledger, planned, found, me)
        document = {
            "schema_version": 1,
            "target": {"repository": state["project"], "merge_request": state["iid"]},
            "snapshot": {"head_sha": head, "diff_version": state["refs"]["start_sha"]},
            "remote": {"head_sha": refs["head_sha"], "diff_version": refs.get("start_sha"),
                       "mergeability": _mergeability(info), "existing_fingerprints": sorted(found)},
            "operations": [],
        }
        if "conditions_met" in batch:
            document["conditions_met"] = batch["conditions_met"]
        for request in planned:
            item = {"operation_id": request["key"], "idempotency_key": request["key"], "operation": request["kind"]}
            if request["fingerprint"]:
                item["finding_fingerprint"] = request["fingerprint"]
            if request["position"]:
                position = request["position"]
                item["position"] = dict(position, path=position["new_path"], commentable=True,
                                        new_line=position.get("new_line") or position.get("old_line"))
            document["operations"].append(item)
        try:
            result, _ = guard.validate_document(document, ledger)
        except ValidationError as error:
            short = re.match(r"no grant covers (\S+)", str(error))
            if not (revoked and short and short.group(1) in revoked["operations"]):
                raise
            raise ValidationError(
                f"{error}. The grant given here was not recorded: a grant of the same scope was revoked. If the "
                "user has authorized it again, record that with validate_publication.py grant --input <file> "
                f"--ledger {snapshot.quoted(ledger_path)} (schema_version 1, a new grant_id, repository, "
                "merge_requests, operations, source)") from None
        for request, answer in zip(planned, result["results"]):
            same = ""
            if answer["next_action"] == "attempt" and request["position"] and not request["distinct"]:
                same = _already_raised(request, open_threads, lost)
            if same:
                entry = ledger["operations"][request["key"]]
                entry["state"] = "failed"  # reserved but never sent
                lines.append(f"skipped {request['label']}: already raised in open thread {same}; reply there, "
                             'or set "distinct": true if it is a different problem'
                             + (" (the thread's line could not be placed in a file this large)" if same in lost else ""))
            elif answer["next_action"] == "attempt":
                pending.append(request)
                ledger["operations"][request["key"]]["via"] = "publish"
            else:
                reason = ", ".join(answer["reasons"])
                thread = settled.get(request["fingerprint"])
                if thread:
                    reason += f" in resolved thread {thread}; if the defect is back, reopen it and reply"
                lines.append(f"skipped {request['label']}: {reason}")
        if not dry_run:
            atomic_write_json(ledger_path, ledger)
    # The note reports what the other writes did; approval is last, so that a failed write can hold it back.
    pending.sort(key=lambda r: (r["kind"] == "approve", r["summary"]))
    if dry_run:
        return lines + [f"would send {r['label']}" for r in pending], refused

    status = 0
    resolved = {r["thread"]: all(n.get("resolved") for n in live.get(r["thread"]) or [] if n.get("resolvable"))
                for r in planned if r["kind"] in ("resolve", "reopen")}
    for number, request in enumerate(pending):
        os.utime(run_lock)  # a long batch must not look abandoned
        if request["kind"] == "approve" and (status or after_failure):
            _record(ledger_path, request["key"], "failed", error="not sent")
            lines.append(f"NOT SENT {request['label']}: an earlier write failed; run the same command again")
            continue
        if request["summary"] and resolved:
            shared = batch["_result"]  # the block the run prints says the same as the note
            shared.update(rules.after_resolving(shared, state, resolved))
            request["body"] = summary_body(request["said"], batch, head)
        _record(ledger_path, request["key"], "attempted")
        try:
            remote_id = _write(transport, base, request, head)
        except Exception as error:  # any failure after sending leaves the outcome unknown
            if not isinstance(error, TransportError):
                error = TransportError(f"{type(error).__name__}: {error}", 0, True)
            outcome = "uncertain" if error.sent else "failed"
            _record(ledger_path, request["key"], outcome, error=str(error))
            lines.append(f"{outcome.upper()} {request['label']}: {error}")
            status = 5
            if error.sent or not error.status:
                for rest in pending[number + 1:]:
                    _record(ledger_path, rest["key"], "failed", error="not sent")
                    lines.append(f"NOT SENT {rest['label']}")
                lines.append("Run the same command again: it reads the remote before retrying anything.")
                break
            continue
        _record(ledger_path, request["key"], "confirmed", remote_id, undoes=request["undoes"])
        if request["kind"] in ("resolve", "reopen"):
            resolved[request["thread"]] = request["kind"] == "resolve"
        lines.append(f"confirmed {request['label']} -> {remote_id}")
    return lines, status or refused


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, help="when the input does not name it")
    parser.add_argument("--ledger", type=Path, help="default: ledger.json in the snapshot")
    parser.add_argument("--host")
    parser.add_argument("--token-env")
    parser.add_argument("--glab", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        document = load_json(args.input)
        rounds = document.get("rounds") or [document]
        if not isinstance(rounds, list):
            raise ValidationError("rounds must be a list")
        for batch in rounds:
            batch.pop("_result", None)  # only this run computes it
        if args.snapshot:
            for batch in rounds:
                if Path(batch.setdefault("snapshot", str(args.snapshot))).resolve() != args.snapshot.resolve():
                    raise ValidationError("nothing sent: --snapshot is not the round's \"snapshot\"; drop the flag")
        untyped = [batch.get("snapshot") for batch in rounds if batch.get("items") is None and batch.get("operations")]
        if untyped:  # every write is bound to a computed result
            raise ValidationError('every round that writes needs "items" ([] when nothing was found): '
                                  + ", ".join(map(str, untyped)))
        typed = [batch for batch in rounds if batch.get("items") is not None]
        if not all(batch.get("snapshot") for batch in rounds):
            raise ValidationError("name the snapshot directory")
        for batch in rounds if args.host else []:
            reviewed = snapshot.load(Path(batch["snapshot"])).get("host")
            if _netloc(args.host) != reviewed:
                raise ValidationError(f"nothing sent: --host {args.host} is not the host this was reviewed on "
                                      f"({reviewed})")

        def connector(state):
            return connect(args.host or state["host"] or None, args.token_env, args.glab)

        if typed:  # all rounds together: they are one delivery group
            results, problems = rules.evaluate(typed, connector)
            if problems:
                text = "REFUSED, nothing sent. Fix every item below and run the same command again.\n"
                sys.stdout.buffer.write((text + "\n".join(problems)).encode("utf-8") + b"\n")
                return 2
            for batch, result in zip(typed, results):
                batch["_result"] = result
        for batch in rounds:  # a quick action in any round stops the writes of all of them
            if batch.get("operations"):
                out = Path(batch["snapshot"])
                try:
                    plan(out, snapshot.load(out), _refused_by_result(batch))
                except guard.QuickAction:
                    raise
                except (ValidationError, snapshot.SnapshotError):
                    pass  # reported under its own round below
        status, failed, reports = 0, False, []  # a refused approval is not a failed write
        for batch in rounds:
            out = Path(batch["snapshot"])
            lines = ["nothing to send: the round has no operations"]
            try:
                if batch.get("operations") or not batch.get("_result"):
                    state = snapshot.load(out)
                    transport = connect(args.host or state["host"], args.token_env, args.glab)
                    lines, code = publish(transport, out, args.ledger or out / "ledger.json", batch, args.dry_run,
                                          after_failure=failed)
                    status, failed = status or code, failed or code not in (0, 2)
            except LockedError:
                lines, status, failed = ["ledger is locked: another run is publishing"], 4, True
            except (ValidationError, snapshot.SnapshotError, TransportError) as error:
                asked = {op.get("kind") for op in batch.get("operations") or []}
                refusal = asked == {"approve"} and isinstance(error, ValidationError)  # not a failed write
                lines, status, failed = [f"nothing sent: {error}"], 2, failed or not refusal
            except Exception as error:  # the rounds already sent must still be reported
                lines, status, failed = [f"STOPPED: {type(error).__name__}: {error}; a write of this round may "
                                         "have been sent; run the same command again"], 1, True
            reports.append((out, batch, lines))
        approving = [] if args.dry_run else [
            lines for _, batch, lines in reports
            if batch.get("_result") and any(op.get("kind") == "approve" for op in batch.get("operations") or [])]
        if approving:  # an approval changes the merge facts the blocks report
            try:
                fresh, problems = rules.evaluate(typed, connector, reread=True)
            except (ValidationError, snapshot.SnapshotError, TransportError) as error:
                fresh, problems = [], [str(error)]
            for batch, result in zip(typed, fresh):
                batch["_result"] = result
            if problems:
                for lines in approving:
                    lines.append("Merge facts were not read again after approval (" + "; ".join(problems)
                                 + "): the block above predates it.")
        for out, batch, lines in reports:
            block = [rules.render(batch["_result"])] if batch.get("_result") else []
            sys.stdout.buffer.write("\n".join([f"== {out}"] + block + lines).encode("utf-8") + b"\n")
        return status
    except (ValidationError, snapshot.SnapshotError) as error:
        sys.stderr.write(f"{error}\n")
        return 2
    except Exception as error:
        sys.stderr.write(f"{type(error).__name__}: {error}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
