"""The gates a project policy states, so the computed result can hold for each one.

Each list item under a "Merge gates" or "Delivery gates" heading is one gate; lines nested
or wrapped under it belong to it. A gate section with no list item is one gate that nobody
can answer, so a gate written another way is never taken for no gate.
"""
from __future__ import annotations

import hashlib
import re

HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(.*)")
ITEM = re.compile(r"([ \t]*)(?:[-*+]|\d{1,3}[.)])(?:[ \t]+(.*))?")
GATES = re.compile(r"(merge|delivery) gates?\b")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")


def _fenced(lines: list) -> set:
    """Numbers of the lines inside a closed code fence; a heading there is only an example."""
    inside, start, mark = set(), None, ""
    for number, line in enumerate(lines):
        found = FENCE.match(line)
        if start is None:
            if found:
                start, mark = number, found[1]
        elif found and found[1].startswith(mark) and not line[found.end():].strip():
            inside.update(range(start, number + 1))
            start = None
    return inside


def _sections(text: str) -> list:
    """(scope, list items as lines) for every gate heading."""
    text = re.sub(r"<!--.*?-->", "", text.lstrip("\ufeff"), flags=re.S)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    fenced = _fenced(lines)
    found_sections, current, item, indent, level, blank = [], None, None, None, 0, False
    for number, line in enumerate(lines):
        heading = None if number in fenced else HEADING.fullmatch(line)
        if heading:
            depth = len(heading[1])
            title = " ".join(heading[2].strip(" \t#*_:").split()).lower()
            found = GATES.match(title)
            if found:
                current = []
                found_sections.append((found[1], current))
                level, indent = depth, None
            elif current is not None and depth <= level:
                current = None
            item, blank = None, False
            continue
        if current is None:
            continue
        bullet = None if number in fenced else ITEM.fullmatch(line)
        width = len(bullet[1].expandtabs()) if bullet else 0
        if bullet and (indent is None or width <= indent):
            indent = width if indent is None else indent
            item = [bullet[2] or ""]
            current.append(item)
        elif item is not None and line.strip() and (not blank or line[0] in " \t"):
            item.append(line)
        elif line.strip():
            item = None
        blank = not line.strip()
    return found_sections


def _gate(scope: str, text: str, listed: bool) -> dict:
    return {"id": hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], "scope": scope, "text": text,
            "listed": listed}


def gates(text: str) -> list[dict]:
    """[{id, scope, text, listed}] in the policy's order. The id follows the item's words, not its spacing."""
    found = {}
    for scope, items in _sections(text):
        texts = [" ".join(" ".join(item).split()) for item in items]
        stated = [_gate(scope, t, True) for t in texts if t]
        for gate in stated or [_gate(scope, f"A {scope} gates section without list items", False)]:
            found.setdefault((scope, gate["id"]), gate)
    return list(found.values())
