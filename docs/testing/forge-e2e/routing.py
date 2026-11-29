#!/usr/bin/env python3
"""Routing proxy: can a model pick the right skill from names and descriptions?

  routing.py build <out.md>        write a blind, shuffled question sheet
  routing.py grade <answers.json>  grade {"<number>": "<skill or none>"}

This is a proxy for host routing, never a measurement of it. Standard library only.
"""
import json
import random
import re
import sys
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[3] / "plugin" / "skills"
# Descriptions of outside skills that compete with forge-prototype.
COMPETITORS = {
    "prototype": "Build throwaway code that answers a specific design question - either a minimal "
                 "terminal app (logic/state) or multiple UI variations (visual). Use when user wants "
                 "to validate a design decision before committing to production code.",
    "frontend-design": "Guidance for distinctive, intentional visual design when building new UI or "
                       "reshaping an existing one. Helps with aesthetic direction, typography, and "
                       "making choices that don't read as templated defaults.",
}


def cases():
    found = []
    for path in sorted(SKILLS.glob("forge-*/evals/trigger.json")):
        for case in json.loads(path.read_text(encoding="utf-8")):
            found.append((path.parents[1].name, case))
    random.Random(7).shuffle(found)
    return found


def catalog():
    entries = dict(COMPETITORS)
    for path in sorted(SKILLS.glob("*/SKILL.md")):
        match = re.search(r"^description:\s*(.+)$", path.read_text(encoding="utf-8"), re.M)
        entries[path.parent.name] = match.group(1).strip().strip("\"'")
    return entries


def build(out):
    lines = ["Pick at most one skill for each message, judging only from these names and",
             "descriptions. Answer `none` when no skill fits.", "", "## Skills"]
    lines += ["- {}: {}".format(name, text) for name, text in sorted(catalog().items())]
    lines += ["", "## Messages"]
    lines += ["{}. {}".format(n, case["prompt"]) for n, (_, case) in enumerate(cases(), 1)]
    Path(out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(len(cases()), "messages")


def agrees(skill, case, picked):
    """The expected trigger holds and every host-routing grader is satisfied."""
    if picked == "missing" or (picked == skill) != case["expected"]["trigger"]:
        return False
    checks = [g["check"] for g in case.get("graders", []) if g.get("type") == "host-routing"]
    return all((picked == c["selected_skill"]) == c["selected"] for c in checks)


def grade(answers_path):
    answers = json.loads(Path(answers_path).read_text(encoding="utf-8"))
    failed = []
    for number, (skill, case) in enumerate(cases(), 1):
        picked = answers.get(str(number), "missing")
        if not agrees(skill, case, picked):
            failed.append("{} expected {}={} picked {}: {}".format(
                case["id"], skill, case["expected"]["trigger"], picked, case["prompt"][:110]))
    print("{}/{} agree".format(len(cases()) - len(failed), len(cases())))
    for line in failed:
        print("FAIL", line)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("build", "grade"):
        sys.exit(__doc__)
    {"build": build, "grade": grade}[sys.argv[1]](sys.argv[2])
