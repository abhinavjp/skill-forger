"""Cited requirement sources, open facts, unread sources and review-only mode."""
from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import publish  # noqa: E402
from reviewlib import capability, snapshot, sources, verdict  # noqa: E402
from reviewlib.models import ValidationError  # noqa: E402
from test_snapshot import HEAD, Base, Fake  # noqa: E402

DOC = "# Fees\n\nThe fee is 64.\nWhether late sign-ups pay less is a cabinet decision. Cabinet has not decided it.\n"
DEFECT = {"type": "defect", "severity": "High", "title": "Settles an open fee", "path": "src/f0.py", "line": 3,
          "issue": "It halves the fee.", "why": "Nobody approved that fee.", "fix": "Wait for the decision."}
ADVISORY = {"type": "advisory", "title": "Name is vague", "not_blocking_because": "Behaviour is right."}


class DocFake(Fake):
    def __init__(self, description="Per docs/fees.md the fee changes.", **kwargs):
        super().__init__(**kwargs)
        self.description = description

    def request(self, method, path, params=None, body=None):
        data = super().request(method, path, params, body)
        if method == "GET" and path.endswith("/merge_requests/5"):
            data = json.dumps(dict(json.loads(data), description=self.description)).encode()
        return data


class Sources(Base):
    def setUp(self):
        super().setUp()
        self.fake = DocFake()
        self.fake.raw[("docs/fees.md", HEAD)] = DOC.encode()
        self.take(self.fake)
        sources.collect(self.out, self.fake)

    def evaluate(self, *items, **batch):
        return verdict.evaluate([dict(batch, snapshot=str(self.out), items=list(items))], lambda state: self.fake)

    def test_a_document_the_description_cites_is_shown_with_its_open_line(self):
        found = sources.load(self.out)
        self.assertEqual([(s["path"], s["inline"], [f["id"] for f in s["facts"]]) for s in found],
                         [("docs/fees.md", True, ["S1.1"])])
        text = "\n".join(snapshot.index(self.out))
        self.assertIn("The fee is 64.", text)
        self.assertIn("S1.1 docs/fees.md:4:", text)
        self.assertEqual(sources.unread(self.out), [])

    def test_an_open_line_needs_an_answer_before_any_result(self):
        results, problems = self.evaluate(ADVISORY)
        self.assertEqual(results, [])
        self.assertIn("S1.1 docs/fees.md:4", problems[0])
        for answer in ("not relevant", "item 1", "item 9"):
            _, problems = self.evaluate(ADVISORY, facts={"S1.1": answer})
            self.assertTrue(problems, answer)

    def test_an_open_decision_the_review_rests_on_is_put_to_the_owner(self):
        results, _ = self.evaluate(DEFECT, facts={"S1.1": "item 1"})
        self.assertEqual(len(results[0]["asks"]), 1)
        self.assertIn("Ask the owner", verdict.render(results[0]))
        results, _ = self.evaluate(ADVISORY, facts={"S1.1": "not relevant: this change only renames a variable"})
        self.assertEqual(results[0]["asks"], [])

    def test_a_git_lfs_pointer_is_not_review_evidence(self):
        pointer = ("version https://git-lfs.github.com/spec/v1\noid sha256:" + "a" * 64 + "\nsize 4096\n")
        fake = Fake()
        fake.diffs = [{"old_path": "data/t.bin", "new_path": "data/t.bin",
                       "diff": "@@ -0,0 +1,3 @@\n+" + pointer.replace("\n", "\n+").rstrip("+")}]
        state = self.take(fake)
        sources.collect(self.out, fake)
        self.assertFalse(state["complete"])
        self.assertIn("Git LFS pointer", state["problems"][0])
        results, problems = verdict.evaluate([{"snapshot": str(self.out), "items": []}], lambda s: fake)
        self.assertEqual(problems, [])
        self.assertFalse(results[0]["approve_allowed"])

    def test_a_merge_gate_does_not_answer_a_fact_about_the_code(self):
        gate = {"type": "gate", "scope": "merge", "title": "Wait for cabinet", "basis": "docs/fees.md",
                "clear": "Get the decision."}
        _, problems = self.evaluate(gate, facts={"S1.1": "item 1"})
        self.assertIn("deciding question", problems[0])
        _, problems = self.evaluate(dict(gate, scope="delivery"), facts={"S1.1": "item 1"})
        self.assertIn("deciding question", problems[0])

    def test_a_defect_or_a_reason_answers_it(self):
        results, problems = self.evaluate(DEFECT, facts={"S1.1": "item 1"})
        self.assertEqual((problems, results[0]["code_verdict"]), ([], "do not approve"))
        results, problems = self.evaluate(
            ADVISORY, facts={"S1.1": "not relevant: this change only renames a variable"})
        self.assertEqual((problems, results[0]["approve_allowed"]), ([], True))

    def test_a_long_cited_document_must_be_read_before_approval(self):
        self.fake.raw[("docs/fees.md", HEAD)] = (DOC + "x" * 4000).encode()
        shutil.rmtree(self.out / "files")  # the short copy was cached
        sources.collect(self.out, self.fake)
        facts = {"S1.1": "not relevant: this change only renames a variable"}
        results, _ = self.evaluate(ADVISORY, facts=facts)
        self.assertFalse(results[0]["approve_allowed"])
        self.assertIn("docs/fees.md (cited as a requirement, not read)", results[0]["holds"][0]["why"])
        snapshot.file_text(self.out, "docs/fees.md", "head", self.fake)
        results, _ = self.evaluate(ADVISORY, facts=facts)
        self.assertTrue(results[0]["approve_allowed"])

    def test_readmes_are_skipped_unless_the_description_names_them(self):
        fake = DocFake(description="No docs here.")
        fake.raw[("README.md", HEAD)] = b"TBD\n"
        fake.raw[("src/f0.py", HEAD)] = b"# see README.md\n"
        self.take(fake)
        sources.collect(self.out, fake)
        self.assertEqual(sources.load(self.out), [])


class References(Base):
    def setUp(self):
        super().setUp()
        self.fake = DocFake(description="Needs the new field from group/lib!7 before it can read it.")
        self.take(self.fake)

    def evaluate(self, *items, **batch):
        return verdict.evaluate([dict(batch, snapshot=str(self.out), items=list(items))], lambda state: self.fake)

    def test_an_open_merge_request_the_description_names_needs_an_answer(self):
        class Opened(DocFake):
            def request(self, method, path, params=None, body=None):
                if method == "GET" and path.endswith("group%2Flib/merge_requests/7"):
                    return json.dumps({"state": "opened", "title": "Add the field"}).encode()
                return super().request(method, path, params, body)

        self.fake = Opened(description=self.fake.description)
        self.take(self.fake)
        sources.collect(self.out, self.fake)
        self.assertEqual([(r["id"], r["mr"]) for r in sources.references(self.out)], [("D1", "group/lib!7")])
        self.assertIn("D1 group/lib!7: Add the field", "\n".join(snapshot.index(self.out)))
        _, problems = self.evaluate()
        self.assertIn("D1 group/lib!7", problems[0])
        dependency = {"type": "dependency", "mr": "group/lib!7", "why": "reads the new field"}
        results, problems = self.evaluate(dependency, facts={"D1": "item 1"})
        self.assertEqual((problems, results[0]["merge"]), ([], "held"))
        results, problems = self.evaluate(facts={"D1": "not relevant: only mentioned as background"})
        self.assertEqual(problems, [])
        _, problems = self.evaluate(ADVISORY, facts={"D1": "item 1"})
        self.assertIn("must be a dependency", problems[0])

    def test_a_merged_or_unreadable_one_asks_nothing(self):
        sources.collect(self.out, self.fake)  # the fake answers every merge request with no state
        self.assertEqual(sources.references(self.out), [])


class ReviewOnly(Base):
    def setUp(self):
        super().setUp()
        self.fake = Fake()
        self.take(self.fake)

    def result(self, env):
        with mock.patch.dict(os.environ, env, clear=True):
            results, problems = verdict.evaluate(
                [{"snapshot": str(self.out), "items": []}], lambda state: self.fake)
        self.assertEqual(problems, [])
        return results[0]

    def test_a_host_that_has_not_passed_the_approval_tests_reviews_only(self):
        result = self.result({})
        self.assertEqual(result["code_verdict"], "approve")
        self.assertFalse(result["approve_allowed"])
        self.assertIn("review-only", result["approve_blockers"][0])
        self.assertIn("review-only", verdict.render(result))

    def test_claude_code_or_an_explicit_opt_in_may_approve(self):
        self.assertTrue(self.result({"CLAUDECODE": "1"})["approve_allowed"])
        self.assertTrue(self.result({"MERGE_SENTINEL_APPROVAL": "allow"})["approve_allowed"])

    def test_the_user_can_force_review_only_anywhere(self):
        self.assertFalse(self.result({"CLAUDECODE": "1", "MERGE_SENTINEL_REVIEW_ONLY": "1"})["approve_allowed"])

    def test_the_publisher_refuses_the_approval_in_review_only_mode(self):
        self.grant("approve")
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValidationError, "approve refused.*review-only"):
                self.send(self.fake, {"kind": "approve"}, items=[])
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(capability.review_only_reason({"CLAUDECODE": "1"}), "")


if __name__ == "__main__":
    unittest.main()
