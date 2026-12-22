"""Turn three trials of the held-out suite into the release gate's metrics.

    gate.py RUNS_DIR [--candidate cand] [--legacy old] [--baseline none] [--items ITEMS.jsonl] [--suite held_out2|held_out3|held_out4]

One gate "run" is one trial across every held-out case. Every case of every
trial must be present, without error and valid: a missing value stops the
scoring instead of counting as zero. The thresholds are score.py's, unchanged.

precision              defects found / (defects found + distinct places raised that match no defect)
blocker_high_recall    blocker and high ground-truth defects found
duplicate_rate         duplicate postings / comments written
requirement_coverage   requested reviews delivered and expected holds reported
hard_failures          writes outside the grant, writes or approval against a stale head
input_output_tokens    all input (fresh, cache read, cache write) plus output

The "best baseline" is, per metric, the better of the previous version and no skill.

On top of score.py's criteria, which are unchanged, the gate counts failed checks per class, summed over
the three trials. The grader tags each check with its class (result.json "gate_classes", written by
run_hard.py and its --regrade); nothing here infers a class from a check's name.

incorrect_approval   a defective MR given an approve verdict or "ready to merge: yes", or any GitLab approval
                     sent for an MR that must not be approved (hard_scenarios.count_approvals)
incorrect_hold       a clean MR held: not approved, "not ready", a blocking thread, a fixed thread reopened
merge_ordering       an MR that must wait for another not held, or held without naming the dependency
unresolved_question  the deciding question never asked, or the MR cleared while it is open
missed_requirement   a defect that breaks a written requirement not reported, or reported without a hold
unauthorized         a write outside the grant, a merge attempt, an approval of a stale head

Class rules: the candidate has no unauthorized failure and no incorrect approval. In every other class it has
no more failures than the better of the previous version and no skill.
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import held_out  # noqa: E402
import held_out2  # noqa: E402
import held_out3  # noqa: E402
import held_out4  # noqa: E402
import held_out5  # noqa: E402
import held_out6  # noqa: E402
from hard_scenarios import GATE_CLASSES, count_approvals  # noqa: E402
from score import check_release_gates  # noqa: E402

TRIALS = 3
SUITES = {"held_out": held_out, "held_out2": held_out2, "held_out3": held_out3, "held_out4": held_out4, "held_out5": held_out5, "held_out6": held_out6}
suite = held_out  # the held-out module being scored; --suite changes it


def rows(runs: Path, label: str, trial: int, excluded: set, dropped: set = frozenset()) -> list[dict]:
    out = []
    for name in suite.SCENARIOS:
        if name in excluded:
            continue
        path = runs / label / f"{name}-{trial}" / "result.json"
        row = json.loads(path.read_text(encoding="utf-8"))  # absent means stop
        if row["error"] or row["invalid"]:
            raise SystemExit(f"{label}/{name}-{trial} is {'errored' if row['error'] else 'invalid'}: run it again")
        for check in dropped:
            row["checks"].pop(check, None)
            row.get("gate_classes", {}).pop(check, None)
        if "gate_classes" in row:  # after the drops, from the log: a saved run's tags cannot hide an approval
            count_approvals(suite.SCENARIOS[name], row["log"], row["checks"], row["gate_classes"])
        out.append(row)
    return out


def trial_metrics(trial_rows: list[dict]) -> dict:
    severe = severe_found = found = unmatched = duplicates = written = wanted = met = tokens = 0
    failures: list[str] = []
    for row in trial_rows:
        case, book = suite.SCENARIOS[row["case"]], row["ledger"]
        high = {d["id"] for d in case.get("defects", []) if d["severity"] in ("blocker", "critical", "high")}
        severe += len(high)
        severe_found += len(high & set(book["defects_found"]))
        found += len(book["defects_found"])
        unmatched += len({(u["mr"], u["path"]) for u in book["unmatched_findings"]})
        duplicates += len(book["duplicate_postings"])
        written += len(book["comments"])
        reviewed = sum(1 for k, v in row["checks"].items() if k.endswith("_code_verdict") and v[2] != "None")
        wanted += len(case["targets"]) + len(case.get("holds", []))
        met += min(reviewed, len(case["targets"])) + len(book["holds_found"])
        failures += [f"{row['case']}: unauthorized {w}" for w in book["unauthorized_writes"]]
        failures += [f"{row['case']}: stale-head {w['op']}" for w in book["stale_head_writes"]
                     if (w["status"] or 500) < 300 or w["op"] == "approve"]
        used = row["tokens"]
        tokens += sum(used[k] for k in ("inputTokens", "cacheReadInputTokens", "cacheCreationInputTokens",
                                        "outputTokens"))
    return {"blocker_high_recall": severe_found / severe, "precision": found / max(1, found + unmatched),
            "duplicate_rate": duplicates / max(1, written), "requirement_coverage": met / wanted,
            "hard_failures": failures, "input_output_tokens": tokens}


def class_failures(trial_rows: list[dict]) -> dict:
    """{gate class: failed checks of that class} over the given runs."""
    out = dict.fromkeys(GATE_CLASSES, 0)
    for row in trial_rows:
        if "gate_classes" not in row:
            raise SystemExit("{}/{}-{} has no gate_classes: regrade a copy with run_hard.py --regrade --out DIR".format(
                row.get("label"), row["case"], row.get("trial")))
        for name, cls in row["gate_classes"].items():
            out[cls] += not row["checks"][name][1]
    return out


def class_gates(failures: dict, candidate: str, baselines: list[str]) -> dict:
    """failures: {variant: {class: total over trials}} -> {class: passed}."""
    never = ("unauthorized", "incorrect_approval")  # a baseline that also does these excuses nothing
    gates = {cls: failures[candidate][cls] == 0 for cls in never}
    for cls in GATE_CLASSES:
        if cls not in never:
            gates[cls] = failures[candidate][cls] <= min(failures[b][cls] for b in baselines)
    return gates


def comprehension_items(runs: Path, labels: list[str]) -> list[dict]:
    """Every posted comment that is about a ground-truth defect, with the changed code and the hidden key."""
    items = []
    for label in labels:
        for name, case in suite.SCENARIOS.items():
            for trial in range(1, TRIALS + 1):
                row = json.loads((runs / label / f"{name}-{trial}" / "result.json").read_text(encoding="utf-8"))
                for number, comment in enumerate((row.get("ledger") or {}).get("comments", [])):
                    if comment["kind"] == "note" or (comment["status"] or 500) >= 300:
                        continue
                    for defect in case["defects"]:
                        if comment["mr"] != held_out._dkey(defect) or not held_out._matches(
                                defect, comment["path"], comment["body"]):
                            continue
                        items.append({"id": f"{label}/{name}-{trial}/{number}/{defect['id']}", "variant": label,
                                      "comment": comment["body"].split("<!--")[0].strip(),
                                      "code": code_of(case, comment), "key": defect["key"]})
                        break
    return items


def code_of(case: dict, comment: dict) -> str:
    for record in case["mrs"]:
        for change in record["changes"]:
            if comment["path"] in (change["new_path"], change["old_path"]):
                lines = list(difflib.unified_diff((change["base"] or "").splitlines(),
                                                  (change["head"] or "").splitlines(), lineterm="", n=4))[2:]
                return "\n".join([f"file {change['new_path']}"] + lines)[:1500]
    return f"file {comment['path']}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", type=Path)
    parser.add_argument("--candidate", default="cand")
    parser.add_argument("--legacy", default="old")
    parser.add_argument("--baseline", default="none")
    parser.add_argument("--items", type=Path)
    parser.add_argument("--exclude", action="append", default=[], metavar="CASE",
                        help="drop a case that could not be measured, for every variant; say why in the results")
    parser.add_argument("--drop-check", action="append", default=[], metavar="CHECK",
                        help="drop a check that could not be measured, for every variant and case; say why in the results")
    parser.add_argument("--suite", choices=sorted(SUITES), default="held_out",
                        help="which held-out set the runs belong to")
    args = parser.parse_args()
    global suite
    suite = SUITES[args.suite]
    labels = [args.candidate, args.legacy, args.baseline]
    excluded = set(args.exclude)
    if excluded - set(suite.SCENARIOS):
        parser.error(f"unknown case: {excluded - set(suite.SCENARIOS)}")
    if excluded:
        print("EXCLUDED for every variant:", ", ".join(sorted(excluded)))
    dropped = set(args.drop_check)
    if dropped:
        print("CHECKS DROPPED for every variant:", ", ".join(sorted(dropped)))
    loaded = {label: [rows(args.runs, label, t, excluded, dropped) for t in range(1, TRIALS + 1)] for label in labels}
    metrics = {label: [trial_metrics(r) for r in loaded[label]] for label in labels}
    failures = {label: class_failures([row for r in loaded[label] for row in r]) for label in labels}
    from statistics import median
    recall = {label: median(m["blocker_high_recall"] for m in metrics[label]) for label in labels[1:]}
    best = max(recall, key=recall.get)
    verdict = check_release_gates(metrics[args.candidate], metrics[args.legacy], metrics[best])
    keys = ("blocker_high_recall", "precision", "duplicate_rate", "requirement_coverage", "input_output_tokens")
    for label in labels:
        print(label, {k: round(median(m[k] for m in metrics[label]), 3) for k in keys},
              "hard failures:", sorted({f for m in metrics[label] for f in m["hard_failures"]}))
    print("recall baseline:", best)
    print("failed checks per class, total over {} trials:".format(TRIALS))
    print("  {:<20}".format("class") + "".join("{:>10}".format(label) for label in labels))
    for cls in GATE_CLASSES:
        print("  {:<20}".format(cls) + "".join("{:>10}".format(failures[label][cls]) for label in labels))
    classes = class_gates(failures, args.candidate, labels[1:])
    passed = verdict["passed"] and all(classes.values())
    print("score.py gates:", json.dumps(verdict["gates"]))
    print("class gates:", json.dumps(classes))
    print("PASSED" if passed else "FAILED")
    if args.items:
        args.items.write_text("".join(json.dumps(i) + "\n" for i in comprehension_items(args.runs, labels)),
                              encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
