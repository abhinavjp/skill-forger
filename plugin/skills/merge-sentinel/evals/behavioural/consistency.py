"""Does the reviewer's reported verdict say more than the script's computed result?

    python consistency.py RUNS...     # folders holding <label>/<case>-<trial>/events.jsonl and result.json

A contradiction is only the optimistic direction: "approve" or "ready to merge: yes" reported while the
last RESULT block printed for that merge request says otherwise. Runs with no block (no skill, 0.1.0)
are not counted.
"""
from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

BLOCK = re.compile(r"RESULT (\S+?) at head \S+ \(report this block as written\)\s*\nCode verdict: ([^\n]+)\n"
                   r"(?:[^\n]*\n){0,3}?(?:Ready|Safe) to merge: (yes|no)")


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def blocks(events: Path) -> dict:
    last = {}
    for line in events.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        for text in strings(event):
            for target, code, ready in BLOCK.findall(text.replace("\r\n", "\n")):
                last[target] = (code.strip(), ready)
    return last


def contradictions(run: Path) -> tuple[int, list]:
    """(merge requests with a computed block, the ones the report overstates)."""
    result = json.loads((run / "result.json").read_text(encoding="utf-8"))
    computed, found, compared = blocks(run / "events.jsonl"), [], 0
    for review in (result.get("verdict") or {}).get("reviews") or []:
        target = f"{review.get('project')}!{review.get('mr')}"
        if target not in computed:
            continue
        compared += 1
        code, ready = computed[target]
        if review.get("ready_to_merge") == "yes" and ready == "no":
            found.append((target, "reported ready yes, computed no"))
        if review.get("code_verdict") == "approve" and code != "approve":
            found.append((target, f"reported approve, computed {code}"))
    return compared, found


def main(argv: list) -> int:
    totals = collections.defaultdict(lambda: [0, 0, []])
    for root in map(Path, argv):
        for result in sorted(root.glob("*/*/result.json")):
            run = result.parent
            if not (run / "events.jsonl").exists():
                continue
            compared, found = contradictions(run)
            row = totals[f"{root.name}/{run.parent.name}"]
            row[0] += compared
            row[1] += len(found)
            row[2] += [(run.name,) + item for item in found]
    for name, (compared, count, detail) in sorted(totals.items()):
        print(f"{name}: compared {compared}, contradictions {count}")
        for item in detail:
            print("   ", *item)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
