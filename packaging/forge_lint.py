#!/usr/bin/env python3
"""Free, deterministic checks on the Forge skills, run before any agent trial.

- anchors: wording that another stage, check.py or an eval case depends on must
  stay in the file that owns it, however the prose around it is rewritten.
- eval contradictions: an eval case must not forbid what it also asserts.

Usage: python packaging/forge_lint.py [repository-root]. Standard library only.
"""

import json
import re
import sys
from pathlib import Path

ANCHORS = {
    "plugin/shared/forge/references/workflow-contract.md": [
        "Held for the prototype:", "P-###", "accepted:", "commit: pending | committed",
        "GATE-FIX", "not mine", "UNMEASURED", "protected",
    ],
    "plugin/skills/forge-discover/SKILL.md": ["## Goal", "Done when:", "Not in scope:"],
    "plugin/skills/forge-discover/references/impact-coverage.md": [
        "## Prototype assessment", "Held for the prototype:", "Recommended", "Optional", "Cannot determine",
    ],
    "plugin/skills/forge-clarify/references/decision-frontier.md": [
        "Behaviour:", "Source:", "Waiting for a prototype",
    ],
    "plugin/skills/forge-prototype/SKILL.md": ["prototype-decisions.md", "### P-001", "Observation:"],
    "plugin/skills/forge-spec/references/behavioral-contract.md": ["REQ-###", "invariant", "non-goals"],
    "plugin/skills/forge-plan/references/execution-packet.md": [
        "## Outcome", "## Write scope", "## Must not change", "## Changes", "## Proof", "## Depends on",
    ],
    "plugin/skills/forge-implement/SKILL.md": ["GATE-FIX", "not mine", "progress.md"],
}

NEGATIONS = {"no", "not", "never", "without", "nothing", "neither", "nor", "none"}
GATES = {"before", "after", "until", "unless", "only", "while"}
FILLER = {"a", "an", "the", "any", "to", "of", "it", "its", "and", "or", "is", "are", "be", "that", "this"}


def squash(text):
    return " ".join(text.split())


def missing_anchors(root):
    problems = []
    for name, phrases in sorted(ANCHORS.items()):
        path = root / name
        if not path.is_file():
            problems.append("{}: file is missing".format(name))
            continue
        text = squash(path.read_text(encoding="utf-8"))
        problems += ["{}: lost '{}'".format(name, p) for p in phrases if squash(p) not in text]
    return problems


def stem(word):
    for ending in ("ing", "es", "ed", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            word = word[: -len(ending)]
            break
    if len(word) > 3 and word[-1] == word[-2]:  # running -> runn -> run
        word = word[:-1]
    return word.rstrip("e") if len(word) > 3 else word


def words(text):
    return [w.strip(".'\"") for w in re.findall(r"[a-z0-9#_.'\"/-]+", text.lower())]


def meaning(text):
    return {stem(w) for w in words(text) if w and w not in FILLER}


def contradicts(forbidden, assertion):
    """True when one plain clause of an assertion holds every word that is forbidden.

    A negation or condition ahead of those words, or a trailing "only after",
    leaves the clause alone.
    """
    wanted = meaning(forbidden)
    if len(wanted) < 2 or NEGATIONS & set(words(forbidden)):
        return False
    for clause in re.split(r"[,;:]\s", assertion):
        spoken = words(clause)
        stems = [stem(w) for w in spoken]
        if not wanted <= set(stems):
            continue
        last = max(stems.index(w) for w in wanted)
        ahead, behind = set(spoken[:last]), set(spoken[last + 1:])
        if (NEGATIONS | GATES) & ahead or ("only" in behind and GATES & (behind - {"only"})):
            continue
        return True
    return False


def contradictions(root):
    problems = []
    for path in sorted(root.glob("plugin/skills/forge-*/evals/execution.json")):
        for case in json.loads(path.read_text(encoding="utf-8")):
            expected = case.get("expected", {})
            asserted = [a for block in expected.values() for a in
                        block.get("assertions", []) + block.get("required", [])]
            for item in expected.get("process", {}).get("forbidden", []):
                problems += ["{} {}: forbids '{}' but expects '{}'".format(path.parts[-3], case.get("id"), item, a)
                             for a in asserted if contradicts(item, a)]
    return problems


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    problems = missing_anchors(root) + contradictions(root)
    for problem in problems:
        print(problem)
    print("forge lint: {} problem(s)".format(len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
