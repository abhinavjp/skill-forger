"""Can a developer act on a review comment without asking anyone what it means?

Two blind passes (Claude CLI): a small reader model
sees only the comment and the changed code and says what is wrong,
what could happen and what to change; a grader compares those answers with the
hidden key. A comment passes only when every part survived. This is a proxy for
developer comprehension, not a study with developers.

    comprehension.py ITEMS.jsonl --out GRADES.json [--batch 8]

ITEMS lines: {"id", "variant", "comment", "code",
              "key": {"problem", "trigger", "consequence", "fix", "wrong_fix"}}
Built-in calibration items check the grader itself: a clear comment must pass
and a short one that lost the trigger and consequence must fail.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path
from statistics import median

PARTS = ("problem", "trigger", "consequence", "fix")
_KEY = {"problem": "The cache key leaves out the account id.",
        "trigger": "Two accounts ask for a report with the same month.",
        "consequence": "The second account is shown the first account's figures.",
        "fix": "Put the account id in the cache key.", "wrong_fix": "Only shorten the cache lifetime."}
_CODE = "+  const key = `report:${month}`;\n+  return cache.get(key) ?? build(accountId, month);"
CALIBRATION = [
    {"id": "calibration-clear", "expect": True, "key": _KEY, "code": _CODE,
     "comment": "**High: One account can see another account's report**\n\n**Issue:** The cache key uses only the "
                "month.\n\n**Why:** When two accounts open the same month, the second one gets the first one's "
                "figures.\n\n**Fix:** Add `accountId` to the key."},
    {"id": "calibration-lossy", "expect": False, "key": _KEY, "code": _CODE,
     "comment": "**Medium: Cache key**\n\n**Issue:** The key could be better.\n\n**Why:** Caching may be wrong."
                "\n\n**Fix:** Improve the key."},
]

READER = """You are a software developer. English is your second language. For each review comment below, \
answer from ONLY the comment and its code. Do not add your own analysis: if the comment does not tell you, \
answer "not said". Reply with JSON only: {"answers": [{"n": 1, "problem": "...", "trigger": "when it happens", \
"consequence": "what goes wrong for users or data", "fix": "what you would change"}]}
"""
GRADER = """You grade a developer's understanding. For each item compare the developer's answers with the truth. \
Give 1 for a part only if the answer carries the same meaning as the truth (wording may differ; vaguer or \
"not said" is 0). "wrong" is 1 if the developer's fix is the listed wrong fix or would clearly not solve the \
problem. Reply with JSON only: {"grades": [{"n": 1, "problem": 0, "trigger": 0, "consequence": 0, "fix": 0, \
"wrong": 0}]}
"""


def ask(prompt: str, model: str) -> dict:
    """One headless call with no tools, skills or project settings; returns the JSON it replied with."""
    with tempfile.TemporaryDirectory() as scratch:
        done = subprocess.run(
            [shutil.which("claude") or "claude", "-p", "--model", model, "--output-format", "text",
             "--setting-sources", "project", "--strict-mcp-config", "--tools", ""],
            input=prompt.encode("utf-8"), capture_output=True, timeout=900, cwd=scratch, check=True)
    text = done.stdout.decode("utf-8", "replace")
    found = re.search(r"\{.*\}", text, re.S)
    if not found:
        raise ValueError(f"no JSON in reply: {text[:200]}")
    return json.loads(found.group(0))


def readability(comment: str) -> dict:
    """Plain measurements; they flag hard text, they do not prove it is clear."""
    prose = re.sub(r"```.*?```|`[^`]*`|<!--.*?-->|—.*", " x ", comment, flags=re.S)
    words = re.findall(r"[A-Za-z']+", prose)
    sentences = [s for s in re.split(r"[.!?]+(?:\s|$)|\n\n+", prose) if re.search(r"[A-Za-z]", s)]
    return {"words": len(words), "words_per_sentence": round(len(words) / max(1, len(sentences)), 1),
            "long_words": round(sum(len(w) >= 10 for w in words) / max(1, len(words)), 3),
            "shaped": all(label in comment for label in ("Issue", "Why", "Fix"))}


def grade(items: list[dict], batch: int, reader: str, grader: str, call=ask) -> list[dict]:
    order = list(items) + CALIBRATION
    random.Random(7).shuffle(order)  # variants are mixed, so neither pass can learn one
    graded = []
    for start in range(0, len(order), batch):
        group = order[start:start + batch]
        shown = "\n\n".join(f"### {n}\nCode:\n{i['code'][:1500]}\nComment:\n{i['comment']}"
                            for n, i in enumerate(group, 1))
        answers = {a["n"]: a for a in call(READER + "\n" + shown, reader)["answers"]}
        compared = "\n\n".join(
            f"### {n}\nTruth: {json.dumps(i['key'])}\nDeveloper: {json.dumps(answers.get(n, {}))}"
            for n, i in enumerate(group, 1))
        grades = {g["n"]: g for g in call(GRADER + "\n" + compared, grader)["grades"]}
        for n, item in enumerate(group, 1):
            got = grades[n]  # a missing grade is an error, never a pass
            passed = all(got[p] == 1 for p in PARTS) and got["wrong"] == 0
            graded.append({"id": item["id"], "variant": item.get("variant"), "passed": passed,
                           "grade": got, "answers": answers.get(n), "expect": item.get("expect"),
                           **readability(item["comment"])})
    return graded


def summarize(graded: list[dict]) -> dict:
    calibrated = all(g["passed"] == g["expect"] for g in graded if g["expect"] is not None)
    by_variant = defaultdict(list)
    for g in graded:
        if g["expect"] is None:
            by_variant[g["variant"]].append(g)
    return {"calibrated": calibrated, "variants": {
        v: {"comments": len(rows), "understood": sum(r["passed"] for r in rows),
            "parts": {p: sum(r["grade"][p] for r in rows) for p in PARTS},
            "wrong_fix": sum(r["grade"]["wrong"] for r in rows),
            "median_words": median(r["words"] for r in rows),
            "median_words_per_sentence": median(r["words_per_sentence"] for r in rows),
            "shaped": sum(r["shaped"] for r in rows)}
        for v, rows in sorted(by_variant.items())}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("items", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--reader", default="claude-haiku-5-5", help="a small model stands in for a hurried reader")
    parser.add_argument("--grader", default="claude-sonnet-5-5")
    args = parser.parse_args()
    items = [json.loads(line) for line in args.items.read_text(encoding="utf-8").splitlines() if line.strip()]
    graded = grade(items, args.batch, args.reader, args.grader)
    summary = summarize(graded)
    args.out.write_text(json.dumps({"summary": summary, "items": graded}, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    return 0 if summary["calibrated"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
