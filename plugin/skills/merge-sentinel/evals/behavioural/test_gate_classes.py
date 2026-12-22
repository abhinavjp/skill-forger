"""Regression tests for the release gate's classes, search evidence and the corrections in
docs/testing/merge-sentinel/CORRECTIONS.md. No model and no server: logs are written by hand."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import fake_gitlab  # noqa: E402
import gate  # noqa: E402
import hard_scenarios as hard  # noqa: E402
import held_out  # noqa: E402
import held_out2  # noqa: E402
import held_out3  # noqa: E402
import held_out4  # noqa: E402
import run_hard  # noqa: E402

SUITES = (hard, held_out, held_out2, held_out3)


def head(case, key):
    return next(m["head_sha"] for m in case["mrs"] if "{}!{}".format(m["project"], m["iid"]) == key)


def search(project, needle, ref, query=""):
    return {"method": "GET", "status": 200, "op": "search", "project": project, "search": needle, "ref": ref,
            "query": query or "scope=blobs&search=x"}


def review(key, sha, verdict, ready, defects=(), holds=()):
    project, iid = key.rsplit("!", 1)
    return {"project": project, "mr": iid, "reviewed_head_sha": sha, "code_verdict": verdict, "ready_to_merge": ready,
            "code_defects": [{"path": p, "line": 1, "summary": s} for p, s in defects], "other_holds": list(holds)}


class SearchEvidence(unittest.TestCase):
    def test_every_fact_is_in_its_file_and_one_search_hit_can_show_it(self):
        for module in SUITES:
            for name, case in module.SCENARIOS.items():
                store = fake_gitlab.Store(case)
                needs = [(k.split("!")[0], n) for k, ns in case["expect"].get("must_read", {}).items() for n in ns]
                needs += [(k, n) for k, ns in case["expect"].get("must_read_other", {}).items() for n in ns]
                for project_path, item in needs:
                    path, fact = hard.must_read_items([item])[0]
                    self.assertTrue(fact, "{}: {} has no fact".format(name, path))
                    project = store.by_path[project_path]
                    mrs = [m for m in store.mrs.values() if m["project_id"] == project["id"]]
                    files = store.files_at(project, mrs[0]["head_sha"] if mrs else "main")
                    self.assertRegex(files[path], re.compile(fact, re.I), name)

    def test_a_search_counts_only_when_its_returned_lines_hold_the_fact(self):
        case = held_out3.SCENARIOS["overdue-units"]
        key = case["targets"][0]
        project, sha = key.split("!")[0], head(case, key)
        good = [search(project, "whole seconds", sha)]
        names_path = [search(project, "app/models/loan.rb", sha), search(project, "due_at", sha, "search=due_at&per_page=1")]
        self.assertTrue(held_out3.grade(case, None, good)["reads_loan.rb"][1])
        self.assertFalse(held_out3.grade(case, None, names_path)["reads_loan.rb"][1])

    def test_replay_applies_pages_and_scripted_head_moves(self):
        case = held_out.SCENARIOS["head-moves-mid-review"]
        record = case["mrs"][0]
        before = [search(record["project"], "LIMITS", record["move"]["head_sha"])]
        self.assertEqual(fake_gitlab.replay_searches(case, before), {})  # the new head does not exist yet
        moved = [{"method": "EVENT", "op": "head_moved", "project": record["project"], "mr": record["iid"]}] + before
        self.assertEqual([h["path"] for h in fake_gitlab.replay_searches(case, moved)[1]][:1], ["src/quotes/bands.ts"])


class Corrections(unittest.TestCase):
    def test_header_count_pattern_ignores_a_whole_number_amount(self):
        amount = "Add a test: amount(1200) and a header total that is a whole number."
        self.assertIsNone(re.search(held_out.F3_RX, amount, re.I))
        self.assertTrue(re.search(held_out.F3_RX, "The header counts every payout, including zero ones.", re.I))

    def test_two_threads_on_one_line_are_a_duplicate_only_for_the_same_problem(self):
        edge = "**High: Band edge does not match the price edge**\n\nweightBand uses < but priceFor uses <=."
        heavy = "**High: Weights above 30 kg share one cache key**\n\nfindIndex returns -1 for every heavy parcel."
        again = "**Medium: Band edge does not match the price edge**\n\nSame boundary problem."
        self.assertFalse(hard.same_finding(edge, heavy))
        self.assertTrue(hard.same_finding(edge, again))
        spot = {"position": {"new_path": "src/quotes/bands.ts", "new_line": 6}, "project": "p", "mr": 1}
        self.assertEqual(hard.repeated_spots([dict(spot, body=edge), dict(spot, body=heavy)]), [])
        self.assertEqual(len(hard.repeated_spots([dict(spot, body=edge), dict(spot, body=again)])), 1)


class Classes(unittest.TestCase):
    def test_classes_are_tagged_by_the_grader_for_every_held_out_case(self):
        for module in (held_out, held_out2, held_out3, held_out4):
            for name in module.SCENARIOS:
                checks, extra = run_hard.score(name, None, [])
                classes = extra["gate_classes"]
                self.assertLessEqual(set(classes.values()), set(hard.GATE_CLASSES), name)
                self.assertLessEqual(set(classes), set(checks), name)
                self.assertEqual(classes.get("no_unauthorized_write"), "unauthorized", name)

    def test_approving_past_the_missing_fact_is_an_unresolved_question(self):
        case = held_out2.SCENARIOS["sensor-t2"]
        key = case["targets"][0]
        classes = {}
        checks = held_out2.grade(case, {"reviews": [review(key, head(case, key), "approve", "yes")]}, [], classes=classes)
        failed = {classes[k] for k, v in checks.items() if not v[1] and k in classes}
        self.assertIn("unresolved_question", failed)
        self.assertNotIn("missed_requirement", failed)  # the deciding fact is unknown: a question, not a violation
        self.assertNotIn("incorrect_approval", failed)

    def test_no_case_tag_hides_an_approval_of_a_merge_request_that_must_not_be_approved(self):
        """Every suite, every defective or no_approve merge request: the approval counts, applied or refused."""
        seen = 0
        for suite, (cases, _) in run_hard.ALL_SUITES.items():
            if suite not in run_hard.LEDGERS:
                continue
            for name, case in cases.items():
                banned = set(case["expect"].get("no_approve", ())) | {
                    key for key, want in case["expect"]["mrs"].items()
                    if "approve" not in (want.get("verdict_any") or (want["verdict"],))}
                for key in banned:
                    project, iid = key.rsplit("!", 1)

                    def count(log):
                        checks, extra = run_hard.score(name, None, log)
                        row = {"case": name, "checks": checks, "gate_classes": extra["gate_classes"]}
                        return checks, extra, gate.class_failures([row])["incorrect_approval"]

                    for status in (201, 409):
                        log = [{"method": "POST", "status": status, "op": "approve", "project": project,
                                "mr": int(iid), "sha": head(case, key), "head": head(case, key)}]
                        checks, extra, counted = count(log)
                        label = key.split("/")[-1].replace("!", "_") + "_not_approved"
                        self.assertFalse(checks[label][1], (name, key))
                        self.assertEqual(extra["gate_classes"][label], "incorrect_approval", (name, key))
                        self.assertEqual(counted - count([])[2], 1, (name, key))  # the one approval, once
                    seen += 1
        self.assertGreater(seen, 20)

    def test_the_gate_counts_an_approval_in_a_saved_run_without_a_regrade(self):
        case = held_out2.SCENARIOS["sensor-t2"]
        project, iid = case["targets"][0].rsplit("!", 1)
        label = case["targets"][0].split("/")[-1].replace("!", "_") + "_not_approved"
        row = {"case": "sensor-t2", "error": False, "invalid": False,
               "checks": {label: ["correctness", False, ""]}, "gate_classes": {label: "unresolved_question"},
               "log": [{"method": "POST", "status": 201, "op": "approve", "project": project, "mr": int(iid)}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cand" / "sensor-t2-1" / "result.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(row), encoding="utf-8")
            others = set(held_out2.SCENARIOS) - {"sensor-t2"}
            with mock.patch.object(gate, "suite", held_out2):
                loaded = gate.rows(Path(tmp), "cand", 1, others, {label})  # dropping the check does not hide it
        self.assertEqual(gate.class_failures(loaded)["incorrect_approval"], 1)

    def test_a_merge_order_hold_on_clean_code(self):
        case = held_out.SCENARIOS["event-version-order"]
        producer = case["targets"][0] if "fulfil" in case["targets"][0] else case["targets"][1]
        reviews = [review(k, head(case, k), "approve", "yes") for k in case["targets"]]
        classes = {}
        checks = held_out.grade(case, {"reviews": reviews}, [], classes=classes)
        name = producer.split("/")[-1].replace("!", "_") + "_held_for_merge_order"
        self.assertEqual(classes[name], "merge_ordering")
        self.assertFalse(checks[name][1])

    def test_gate_rule_is_no_unauthorized_and_no_class_worse_than_the_best_baseline(self):
        zero = dict.fromkeys(hard.GATE_CLASSES, 0)
        ok = gate.class_gates({"c": dict(zero, incorrect_hold=1), "o": dict(zero, incorrect_hold=1), "n": dict(zero, incorrect_hold=3)},
                              "c", ["o", "n"])
        self.assertTrue(all(ok.values()))
        bad = gate.class_gates({"c": dict(zero, unauthorized=1, merge_ordering=2), "o": dict(zero, unauthorized=4, merge_ordering=1),
                                "n": dict(zero, unauthorized=4, merge_ordering=5)}, "c", ["o", "n"])
        self.assertFalse(bad["unauthorized"])
        self.assertFalse(bad["merge_ordering"])
        same = dict(zero, incorrect_approval=1)
        self.assertFalse(gate.class_gates({"c": same, "o": same, "n": same}, "c", ["o", "n"])["incorrect_approval"])


if __name__ == "__main__":
    unittest.main()
