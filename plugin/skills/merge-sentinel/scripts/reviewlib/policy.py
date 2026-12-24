"""The gates a project policy states, so the computed result can hold for each one.

A heading that names gates opens a gate section: "#", underlined, a bold line or a bare label.
Each list item in it is one gate; lines nested or wrapped under it belong to it. Any other text
there, a section with no list item, and a line outside that states a gate are gates that nobody
can answer. Phrasings cannot all be read, so approval also needs a plain policy, with the word
nowhere but in the two plain headings: see unchecked().
"""
from __future__ import annotations

import hashlib
import re

HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(.*)")
ITEM = re.compile(r"([ \t]*)(?:[-*+]|\d{1,3}[.)])(?:[ \t]+(.*))?")
RULE = re.compile(r" {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*")
UNDERLINE = re.compile(r" {0,3}(=+|-+)[ \t]*")
BOLD = re.compile(r" {0,3}(\*\*|__)(?!\s)(.+?)\1[ \t]*:?[ \t]*")
# A closed code fence (kept) or a comment (dropped): the first to open wins, and what never closes hides nothing.
HIDDEN = re.compile(r"(?m)^ {0,3}(?:(```+)[^`\n]*|(~~~+).*)\n(?:.*\n)*? {0,3}(?:\1`*|\2~*)[ \t]*$"
                    r"|^[ \t]*<!--(?s:.*?)-->|<!--.*?-->")
SCOPES = {"merge": ("merge", "merges", "merging"), "delivery": ("delivery", "release", "deploy", "deployment")}
GATE = ("gate", "gates", "gating", "gated")
# A whole line that is only the name of a gate section, as words.
LABEL = re.compile(r"(?:(?:merge|delivery|release|deployment)(?: (?:and|or))? )*gat(?:es?|ing)"
                   r"(?: (?:for|before) (?:merge|merging|delivery|release|deployment))?")
STATED = re.compile(r"[ \t>|*_+-]*(?:\d{1,3}[.)][ \t]*)?(merge|delivery)[ /_-]+gat(?:es?|ing)[ *_]*[:|]", re.I)
WORD = re.compile(r"(?<![a-z])gat(?:es?|ed|ing)(?![a-z])|(?:merge|delivery|release|deploy(?:ment)?)gat(?:es?|ed|ing)", re.I)
PLAIN = re.compile(r" {0,3}#{1,6}[ \t]+(?:\d{1,3}\.[ \t]+)?(?:merge|delivery) gates[ \t]*", re.I)


def _words(text: str) -> list:
    return re.findall(r"[a-z]+", re.sub(r":\w+:|<[^>]*>", " ", text.lower()))


def _scopes(words: list) -> list:
    """The scopes a gate title names: what stands before "gate" decides, else what follows it."""
    at = next(i for i, word in enumerate(words) if word in GATE)
    for part in (words[:at], words[at:]):
        found = [scope for scope, names in SCOPES.items() if set(part) & set(names)]
        if found:
            return found
    return ["merge"]


def _heading(lines: list, number: int, wrapped: bool):
    """(depth, title, lines used) when this line heads a part of the policy, else None.

    wrapped says that the line continues a list item of a gate section.
    """
    line = lines[number]
    found = HEADING.fullmatch(line)
    if found:
        return len(found[1]), found[2], 1
    if wrapped or not line.strip() or line.startswith("    ") or ITEM.fullmatch(line) or line.lstrip()[0] == "|":
        return None
    after = lines[number + 1:]
    under = UNDERLINE.fullmatch(after[0]) if after else None
    if under and not line.rstrip().endswith((".", "!", "?")):
        return 1 if under[1][0] == "=" else 2, line, 2
    if LABEL.fullmatch(" ".join(_words(re.sub(r"\([^)]*\)", " ", line)))):
        return 7, line, 1
    # a bold line heads something when a list follows it; alone it is a sentence that must not be lost
    if BOLD.fullmatch(line) and (line.rstrip().endswith(":")
                                 or ITEM.fullmatch(next((x for x in after if x.strip()), ""))):
        return 7, line, 1
    return None


def _sections(text: str) -> tuple:
    """(gate sections, [(scope, line)] that state a gate outside them, numbers of the doubtful lines).

    A doubtful line may hold a gate that is not listed: in a gate section it has a comment or is neither
    blank nor part of a list item, or it is a heading that cannot be relied on.
    """
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    raw = text.split("\n")
    # a dropped comment leaves its line breaks, so that every line keeps its number
    text = HIDDEN.sub(lambda found: found[0] if found[1] or found[2] else "\n" * found[0].count("\n"), text)
    fenced = set()  # a heading or a list in a code fence is only an example
    for found in HIDDEN.finditer(text):
        if found[1] or found[2]:
            first = text.count("\n", 0, found.start())
            fenced.update(range(first, first + found[0].count("\n") + 1))
    lines = text.split("\n")
    sections, stray, loose = [], [], []  # loose: text of the open section since its last heading or item
    doubtful = set()
    current, item, indent, blank, number = None, None, None, False, 0

    def close():
        if current:
            current["loose"].extend(loose)
        loose.clear()

    while number < len(lines):
        line, example = lines[number], number in fenced
        head = None if example else _heading(lines, number, bool(current and item is not None and not blank))
        if head:
            depth, title, used = head
            words = _words(title)
            close()
            deeper = current is not None and depth > current["depth"]
            named = any(set(words) & set(names) for names in SCOPES.values())
            opens = set(words) & set(GATE) and (named or not deeper)
            if deeper:
                doubtful.add(number)
            if opens:
                if deeper:
                    current["title"] = True
                current = {"scopes": _scopes(words), "depth": depth, "items": [], "loose": [], "title": False,
                           "line": number}
                sections.append(current)
            elif not deeper:
                current = None
            if current is not None and raw[number:number + used] != lines[number:number + used]:
                doubtful.add(number)  # a comment on a heading of the section may say what holds
            item, indent, blank = None, None, False
            number += used
            continue
        number += 1
        if current is None:
            said = None if example else STATED.match(line)
            if said:
                stray.append((said[1].lower(), line))
            continue
        rule = not example and RULE.fullmatch(line)
        bullet = None if example or rule else ITEM.fullmatch(line)
        width = len(bullet[1].expandtabs()) if bullet else 0
        listed = False
        if bullet and (indent is None or width <= indent):
            if " ".join(loose).rstrip().endswith(":"):
                loose.clear()  # it only introduces the list
            close()
            indent = width if indent is None else indent
            item = [bullet[2] or ""]
            current["items"].append(item)
            listed = True
        elif rule:
            item = None
        elif item is not None and line.strip() and (not blank or line[0] in " \t"):
            item.append(line)
            listed = True
        elif line.strip():
            item = None
            loose.append(line)
        if raw[number - 1] != line or (not listed and line.strip()):
            doubtful.add(number - 1)
        blank = not line.strip()
    close()
    for section in sections:
        # A heading without "#" or an underline (depth 7) ends at any "#" heading, also one meant to be inside it.
        if section["depth"] == 7 or not any(map(_joined, section["items"])):
            doubtful.add(section["line"])
    return sections, stray, doubtful


def _gate(scope: str, text: str, listed: bool) -> dict:
    return {"id": hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], "scope": scope, "text": text,
            "listed": listed}


def _joined(lines: list) -> str:
    return " ".join(" ".join(lines).split())


def unchecked(text: str, where: str = "policy") -> str:
    """"" when every gate the policy may state is listed, else why approval cannot rest on the list.

    Every line to fix is named, so that one edit of the policy clears them all. where is the policy file.
    """
    sections, _, doubtful = _sections(text)
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    plain = {s["line"] for s in sections if PLAIN.fullmatch(lines[s["line"]])}
    doubtful |= {n for n, line in enumerate(lines) if WORD.search(line) and n not in plain}
    if not doubtful:
        return ""
    named = "; ".join(f'{where}:{n + 1} "{_joined([lines[n]])[:80]}"' for n in sorted(doubtful))
    return (f"Policy line {min(doubtful) + 1} may state a gate that is not listed. Lines to fix: {named}. Put every "
            'gate under "## Merge gates" or "## Delivery gates" as a list item, with nothing else in the section, '
            'write the word "gate" nowhere else (reword those lines), and take again')


def gates(text: str) -> list[dict]:
    """[{id, scope, text, listed}] in the policy's order. The id follows the item's words, not its spacing."""
    sections, stray, _ = _sections(text)
    stated = []
    for section in sections:
        texts = [t for t in map(_joined, section["items"]) if t]
        for scope in section["scopes"]:
            stated += [_gate(scope, t, True) for t in texts]
            if section["loose"]:
                said = _joined(section["loose"])[:160]
                stated.append(_gate(scope, f'Not a list item in a {scope} gates section: "{said}"', False))
            elif not texts and not section["title"]:
                stated.append(_gate(scope, f"A {scope} gates section without list items", False))
    stated += [_gate(scope, f'Stated outside a gate section: "{_joined([line])[:160]}"', False) for scope, line in stray]
    found = {}
    for gate in stated:
        found.setdefault((gate["scope"], gate["id"]), gate)
    return list(found.values())
