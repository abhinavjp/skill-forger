"""The review result is computed from typed items and provider facts, never typed by the reviewer."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import publish  # noqa: E402
import snapshot as snapshot_cli  # noqa: E402
import verdict as verdict_cli  # noqa: E402
from test_snapshot import HEAD, SEEN, Base, Fake  # noqa: E402
from reviewlib import basis, gitlab, snapshot, verdict  # noqa: E402
from reviewlib.models import ValidationError  # noqa: E402

DEFECT = {"type": "defect", "severity": "High", "title": "Retry never stops", "path": "src/f0.py", "line": 3,
          "issue": "The loop has no limit.", "why": "A failing call runs forever.", "fix": "Stop after 3 tries.",
          "origin": "introduced", "status": "confirmed", "blocks": True,
          "blocks_reason": "Every caller of a failing endpoint hangs."}
QUESTION = {"type": "question", "title": "Which unit is amount in?", "search": ["amount_unit"],
            "issue": "src/f0.py:3 reads amount.", "why": "Cents read as euros charge 100 times too much.",
            "fix": "Say which unit the vendor sends.", "severity": "High", "origin": "introduced",
            "status": "unconfirmed", "blocks": True, "blocks_reason": "Customers are charged through line 3.",
            "path": "src/f0.py", "line": 3}
ADVISORY = {"type": "advisory", "title": "Name is vague", "not_blocking_because": "Behaviour is right."}
STATE = {"mode": "gitlab", "project": "group/app", "iid": "5", "refs": {"head_sha": "h" * 40},
         "mr": {"state": "opened", "detailed_merge_status": "mergeable"}, "approvals": {"left": 0},
         "pipeline": {"status": "success", "sha": "h" * 40}, "threads": [], "files": [{}], "problems": []}
NO_FACTS = {"deps": {}, "search": {}, "seen": {}}


def decide(items, state=None, deps=None, **batch):
    return verdict.decide(dict(state or STATE), dict(batch, items=items), dict(NO_FACTS, deps=deps or {}))


class MeasuredFailures(unittest.TestCase):
    """Texts that models filed as optional suggestions although they must block."""

    def test_an_unpublished_spec_filed_as_a_suggestion_is_refused(self):
        item = {"type": "advisory", "title": "Value meaning may change",
                "issue": "The vendor spec that defines status 3 is unpublished; it may change what 3 means.",
                "not_blocking_because": "It is only a suggestion."}
        problems = verdict.lint([item], STATE)
        self.assertEqual(len(problems), 1)
        self.assertIn("finding with blocks: true", problems[0])

    def test_merge_order_filed_as_a_suggestion_is_refused(self):
        item = {"type": "advisory", "title": "Merge order",
                "fix": "Merge only after the other MR that adds the column.", "not_blocking_because": "Process."}
        self.assertIn("dependency", verdict.lint([item], STATE)[0])

    def test_asking_to_confirm_is_refused_and_an_override_is_printed(self):
        item = dict(ADVISORY, fix="Confirm the timeout with the platform team.")
        self.assertTrue(verdict.lint([item], STATE))
        item["override"] = "The timeout only affects a log message."
        self.assertEqual(verdict.lint([item], STATE), [])
        self.assertIn("lint override: The timeout", verdict.render(decide([item])))

    def test_the_same_texts_as_non_deciding_questions_are_refused(self):
        for text in ("The vendor spec that defines status 3 is unpublished; it may change what 3 means.",
                     "Merge only after the other MR that adds the column."):
            item = dict(QUESTION, blocks=False, issue=text, not_blocking_because="Only a question.")
            self.assertEqual(len(verdict.lint([item], STATE)), 1, text)
        self.assertEqual(verdict.lint([dict(QUESTION, blocks=False)], STATE), [])

    def test_a_delivery_gate_naming_another_merge_request_is_refused(self):
        gate = {"type": "gate", "scope": "delivery", "title": "Ship with group/lib!7", "basis": "b", "clear": "c"}
        self.assertIn("dependency", verdict.lint([gate], STATE)[0])

    def test_an_advisory_that_waits_on_an_unsettled_fact_is_refused(self):
        for text in ("Revisit the rounding basis when the bank publishes section 4.",
                     "The notes say the denominator is still undefined; matches the example."):
            self.assertEqual(len(verdict.lint([dict(ADVISORY, not_blocking_because=text)], STATE)), 1, text)
        fine = "Unknown keys return undefined and the caller already handles that."
        self.assertEqual(verdict.lint([dict(ADVISORY, not_blocking_because=fine)], STATE), [])

    def test_a_test_that_verifies_is_not_a_request_to_confirm(self):
        self.assertEqual(verdict.lint([dict(ADVISORY, fix="Add a test to verify the empty case.")], STATE), [])

    def test_a_plain_advisory_passes(self):
        self.assertEqual(verdict.lint([ADVISORY, {"type": "note", "title": "t", "not_blocking_because": "b"}],
                                      STATE), [])


class Lint(unittest.TestCase):
    def test_every_problem_is_reported_at_once(self):
        items = [{"type": "question", "title": "q", "issue": "i", "why": "w", "fix": "f"},
                 {"type": "dependency", "mr": "group/app!5", "why": "w"},
                 {"type": "gate", "title": "Release", "scope": "release"},
                 {"type": "suggestion", "title": "x"},
                 dict(DEFECT, severity="Question")]
        problems = verdict.lint(items, STATE)
        self.assertEqual(len(problems), 5)
        self.assertIn("blocks", problems[0])
        self.assertIn("search", problems[0])
        self.assertIn("OTHER merge request", problems[1])
        self.assertIn("basis", problems[2])

    def test_items_must_be_a_list(self):
        self.assertTrue(verdict.lint(None, STATE))


class Decide(unittest.TestCase):
    def test_severity_sets_the_code_verdict(self):
        self.assertEqual(decide([DEFECT])["code_verdict"], "do not approve")
        self.assertEqual(decide([dict(DEFECT, severity="low")])["code_verdict"], "changes required")
        self.assertEqual(decide([ADVISORY])["code_verdict"], "approve")

    def test_a_deciding_question_is_never_a_clean_approve(self):
        result = decide([QUESTION])
        self.assertEqual((result["code_verdict"], result["merge"], result["approve_allowed"]),
                         ("changes required", "held", False))
        self.assertEqual(decide([dict(QUESTION, blocks=False)])["code_verdict"], "approve")

    def test_clean_review_is_ready_to_merge(self):
        result = decide([])
        self.assertEqual((result["merge"], result["delivery"], result["ready_to_merge"]), ("eligible", "not assessed", True))

    def test_only_a_mergeable_status_is_ready_and_publish_reads_it_the_same(self):
        statuses = (("mergeable", "eligible", "mergeable"), ("can_be_merged", "eligible", "mergeable"),
                    (None, "unknown", "indeterminate"), ("", "unknown", "indeterminate"),
                    ("checking", "unknown", "indeterminate"), ("not_approved", "held", "mergeable"),
                    ("ci_must_pass", "held", "blocked"), ("ci_still_running", "held", "blocked"),
                    ("cannot_be_merged", "held", "blocked"), ("some_new_status", "held", "blocked"))
        for status, merge, guard in statuses:
            for name in ("detailed_merge_status", "merge_status"):
                mr = {"state": "opened", name: status}
                result = decide([], dict(STATE, mr=mr, approvals={"left": None}))
                self.assertEqual((result["merge"], result["ready_to_merge"]), (merge, merge == "eligible"), (name, status))
                self.assertEqual(publish._mergeability(mr), guard, (name, status))
                self.assertTrue(result["approve_allowed"])  # the merge status never refuses the approval itself
                if merge == "held":
                    self.assertIn(status, " ".join(h["title"] for h in result["holds"]))

    def test_provider_facts_hold_the_merge_not_the_code(self):
        facts = [({"draft": True}, "held"), ({"has_conflicts": True}, "held"),
                 ({"detailed_merge_status": "checking"}, "unknown"),
                 ({"detailed_merge_status": "requested_changes"}, "held"),
                 ({"blocking_discussions_resolved": False}, "held")]
        for change, merge in facts:
            state = dict(STATE, mr=dict(STATE["mr"], **change))
            result = decide([], state)
            self.assertEqual((result["code_verdict"], result["merge"]), ("approve", merge), change)
            self.assertTrue(result["approve_allowed"])
        for status, merge in (("failed", "held"), ("running", "unknown"), ("success", "eligible")):
            self.assertEqual(decide([], dict(STATE, pipeline={"status": status, "sha": "h" * 40}))["merge"], merge)
        self.assertEqual(decide([], dict(STATE, approvals={"left": 2}))["merge"], "held")

    def test_a_gate_holds_its_scope(self):
        gate = {"type": "gate", "scope": "delivery", "title": "Vendor spec v2 published",
                "basis": "Release checklist in the issue.", "clear": "Publish the spec."}
        result = decide([gate])
        self.assertEqual((result["merge"], result["delivery"], result["approve_allowed"]), ("eligible", "held", True))
        result = decide([dict(gate, scope="merge")])
        self.assertEqual((result["merge"], result["approve_allowed"]), ("held", False))

    def test_unread_files_and_incomplete_snapshots_block_a_clean_result(self):
        for result in (decide([], unread=["big.sql: too large"]),
                       decide([], dict(STATE, problems=["provider reports 3 changed files, fetched 2"]))):
            self.assertEqual((result["merge"], result["approve_allowed"], result["ready_to_merge"]),
                             ("unknown", False, False))

    def test_local_diff_is_never_ready_to_merge(self):
        result = decide([], {"mode": "local", "repo": "/r", "refs": {"head_sha": "a"}, "files": []})
        self.assertEqual((result["code_verdict"], result["merge"], result["ready_to_merge"]), ("approve", "unknown", False))


class SetAside(unittest.TestCase):
    """A finding is set aside only with a stated reason, and some not at all."""
    UNSEEN = dict(QUESTION, status="not verifiable here", searched_in="this repository", blocks=False)
    REASON = "The only caller caps the retries."

    def refused(self, item, words):
        problems = verdict.lint([dict(item)], STATE)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(words, problems[0])

    def test_not_verifiable_here_filed_as_blocking_is_refused(self):
        self.refused(dict(self.UNSEEN, blocks=True), "never blocks")

    def test_a_high_finding_set_aside_gives_a_reason_of_four_words(self):
        for item in (dict(DEFECT, origin="pre-existing"), dict(DEFECT), dict(QUESTION), self.UNSEEN):
            for reason in ("", "ok", "not a problem"):
                self.refused(dict(item, blocks=False, blocks_reason=reason), "four words")
            self.assertEqual(verdict.lint([dict(item, blocks=False, blocks_reason=self.REASON)], STATE), [])
        self.assertEqual(verdict.lint([dict(DEFECT, severity="Medium", blocks=False, blocks_reason="")], STATE), [])

    def test_an_introduced_blocker_or_critical_is_never_set_aside(self):
        for severity in ("Blocker", "critical"):
            for item in (DEFECT, QUESTION, self.UNSEEN):
                self.refused(dict(item, severity=severity, blocks=False, blocks_reason=self.REASON),
                             "High or lower")
        old = dict(DEFECT, severity="Critical", origin="pre-existing", blocks=False, blocks_reason=self.REASON)
        self.assertEqual(verdict.lint([old], STATE), [])

    def test_merge_order_words_do_not_retype_a_confirmed_defect(self):
        for issue in ("It merges the two maps before the loop.", "The lock is left unreleased on the error path."):
            defect = dict(DEFECT, severity="Low", blocks=False, blocks_reason="", issue=issue)
            self.assertEqual(verdict.lint([defect], STATE), [])
            self.refused(dict(ADVISORY, issue=issue), "sets an order")
        self.refused(dict(DEFECT, severity="Low", blocks=False, issue="Needs the column of !7."),
                     "names another merge request")

    def test_a_requirement_of_none_leaves_nothing_unreviewed(self):
        result = decide([dict(self.UNSEEN, blocks_reason=self.REASON, requirement='"None".')])
        self.assertEqual((result["code_verdict"], result["approve_allowed"]), ("approve", True))


class BlockingRule(unittest.TestCase):
    """Only a finding filed as blocking holds the merge; what could not be checked never does alone."""
    OLD = dict(DEFECT, severity="Low", origin="pre-existing", blocks=False, blocks_reason="")
    ABSENT = dict(QUESTION, title="Storage of the new field is not visible", status="not verifiable here",
                  searched_in="this repository and the two beside it", blocks=False,
                  blocks_reason="The storage code is not here.")

    def judged(self, *items):
        self.assertEqual(verdict.lint(list(items), STATE), [])
        result = decide(list(items))
        return result, verdict.render(result)

    def test_only_low_pre_existing_items_approve_with_comments(self):
        result, text = self.judged(*(dict(self.OLD, title=f"Old flaw {n}") for n in range(4)))
        self.assertEqual((result["code_verdict"], result["merge"], result["approve_allowed"],
                          result["ready_to_merge"]), ("approve", "eligible", True, True))
        self.assertIn("Code verdict: approve with comments\n", text)
        self.assertIn("Comments, do not block:\n- Low, pre-existing: Old flaw 0 (src/f0.py:3)", text)
        self.assertNotIn("Findings:", text)
        note = publish.summary_body(True, {"_result": result, "items": []}, "a" * 40)
        self.assertIn("**Code review: approve with comments**", note)
        self.assertIn("**Comments, do not block**\n- Low, pre-existing: Old flaw 0 (`src/f0.py:3`)", note)

    def test_only_an_absent_package_rated_high_never_requires_changes(self):
        result, text = self.judged(self.ABSENT)
        self.assertEqual((result["code_verdict"], result["approve_allowed"]), ("approve", True))
        self.assertIn("Not checked (not verifiable here):\n- Storage of the new field is not visible "
                      "(src/f0.py:3). Searched in: this repository and the two beside it", text)
        result, text = self.judged(dict(self.ABSENT, status="unconfirmed"))
        self.assertEqual(result["code_verdict"], "approve")
        self.assertIn("Code verdict: approve with comments\n", text)

    def test_what_could_not_check_a_stated_requirement_leaves_the_review_incomplete(self):
        result, text = self.judged(dict(self.ABSENT, requirement="The field is stored."))
        self.assertEqual((result["code_verdict"], result["approve_allowed"], result["ready_to_merge"]),
                         ("incomplete", False, False))
        self.assertIn("covers a stated requirement (The field is stored.)", text)
        note = publish.summary_body(True, {"_result": result, "items": []}, "a" * 40)
        self.assertIn("**Not checked (not verifiable here)**\n- Storage of the new field", note)
        self.assertNotIn("beside it", note)  # where it searched names local folders

    def test_a_traced_unconfirmed_blocker_still_holds(self):
        result, text = self.judged(QUESTION)
        self.assertEqual((result["code_verdict"], result["merge"], result["approve_allowed"]),
                         ("changes required", "held", False))
        self.assertIn("- Question, decides correctness: Which unit is amount in? (src/f0.py:3)", text)
        untraced = {k: v for k, v in QUESTION.items() if k != "line"}
        self.assertIn("failing path you traced", verdict.lint([untraced], STATE)[0])

    def test_a_high_confirmed_introduced_defect_cannot_be_waved_through_without_a_reason(self):
        for severity in verdict.STOPS:
            item = dict(DEFECT, severity=severity, blocks=False, blocks_reason="")
            self.assertIn("blocks_reason", " ".join(verdict.lint([item], STATE)), severity)
        self.assertEqual(verdict.lint([dict(item, blocks_reason="Only the unused admin page calls it.")], STATE), [])
        self.assertEqual(verdict.lint([dict(item, severity="Medium")], STATE), [])

    def test_a_blocking_claim_needs_its_reason_and_place(self):
        for field in ("blocks_reason", "path"):
            self.assertIn(field, verdict.lint([dict(DEFECT, **{field: ""})], STATE)[0])
        older = dict(DEFECT, origin="pre-existing")
        self.assertIn("worsens", verdict.lint([older], STATE)[0])
        self.assertEqual(verdict.lint([dict(older, worsens="The change calls it on every request.")], STATE), [])

    def test_blocking_findings_keep_their_severity_verdicts_and_old_flags_decide_nothing(self):
        for severity, expected in (("Low", "changes required"), ("Medium", "changes required"),
                                   ("High", "do not approve")):
            result, _ = self.judged(dict(DEFECT, severity=severity, blocks_merge=False, decides=False), ADVISORY)
            self.assertEqual((result["code_verdict"], result["approve_allowed"]), (expected, False), severity)

    def test_a_finding_that_leaves_blocks_or_status_out_is_refused(self):
        for field in ("blocks", "status", "origin", "severity"):
            item = {k: v for k, v in DEFECT.items() if k != field}
            self.assertIn(field, verdict.lint([item], STATE)[0])
            self.assertEqual(decide([DEFECT])["approve_allowed"], False)
        self.assertIn("confirmed finding is a defect", verdict.lint([dict(DEFECT, status="unconfirmed")], STATE)[0])
        self.assertIn("confirmed finding is a defect", verdict.lint([dict(QUESTION, status="confirmed")], STATE)[0])

    def test_a_not_found_claim_names_where_it_searched(self):
        absent = {k: v for k, v in self.ABSENT.items() if k != "searched_in"}
        self.assertIn("searched_in", verdict.lint([absent], STATE)[0])
        claim = dict(QUESTION, issue="The handler was not found.")
        self.assertIn("searched_in", verdict.lint([claim], STATE)[0])
        self.assertEqual(verdict.lint([dict(claim, searched_in="this repository")], STATE), [])

    def test_a_round_that_would_approve_still_says_what_it_relies_on(self):
        for item in (self.OLD, self.ABSENT):
            self.assertIn("relies_on", basis.problems(Path("."), STATE, {"items": [item]}, None)[0])
        fact = {"fact": "the package stores it", "status": "open", "item": 1}
        self.assertEqual(basis.problems(Path("."), STATE, {"items": [self.ABSENT], "relies_on": [fact]}, None), [])
        for item in (self.OLD, ADVISORY, dict(QUESTION, blocks=False)):
            problems = basis.problems(Path("."), STATE, {"items": [item], "relies_on": [fact]}, None)
            self.assertIn("it is open", problems[0])


class Dependencies(unittest.TestCase):
    DEP = {"type": "dependency", "mr": "group/lib!7", "why": "This change calls lib's new parse()."}

    def test_the_hold_falls_on_the_one_that_waits(self):
        waits = decide([self.DEP], deps={"group/lib!7": "opened"})
        first = decide([], dict(STATE, project="group/lib", iid="7"))
        self.assertEqual((waits["code_verdict"], waits["merge"], waits["approve_allowed"]), ("approve", "held", False))
        self.assertIn("Merge after group/lib!7", verdict.render(waits))
        self.assertEqual(first["merge"], "eligible")
        verdict.group([waits, first])
        self.assertEqual((waits["delivery"], first["delivery"], first["merge"]), ("held", "held", "eligible"))

    def test_group_holds_cite_only_rounds_held_on_their_own(self):
        def rounds():
            return [decide([], dict(STATE, iid="1")), decide([self.DEP], dict(STATE, iid="2"),
                                                               deps={"group/lib!7": "opened"}),
                    decide([], dict(STATE, iid="3"))]
        results = rounds()
        verdict.group(results)
        self.assertEqual([r["delivery"] for r in results], ["held", "held", "held"])
        cited = [[h["title"] for h in r["holds"] if h["title"].startswith("Group waits")] for r in results]
        self.assertEqual(cited, [["Group waits for group/app!2"], [], ["Group waits for group/app!2"]])

    def test_a_merged_dependency_holds_nothing(self):
        result = decide([self.DEP], deps={"group/lib!7": "merged"})
        self.assertEqual((result["merge"], result["approve_allowed"]), ("eligible", True))

    def test_an_unreadable_dependency_holds(self):
        result = decide([dict(self.DEP, mr="!7")], deps={"group/app!7": "unreadable (403)"})
        self.assertEqual(result["merge"], "held")


class SearchBeforeAsking(Base):
    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.email=a@b.c", "-c", "user.name=a", *args],
                       check=True, capture_output=True)

    def setUp(self):
        super().setUp()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        (self.repo / "units.py").write_text("AMOUNT_UNIT = 'cents'\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "one")
        self.git("branch", "base")
        (self.repo / "pay.py").write_text("total = amount * 100\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "two")
        snapshot.fetch_local(str(self.repo), "base", "HEAD", self.out)
        self.finished(self.out)

    def evaluate(self, *items):
        return verdict.evaluate([{"snapshot": str(self.out), "relies_on": [], "items": list(items)}], lambda state: None)

    def test_a_question_the_code_answers_is_refused_with_the_hits(self):
        question = dict(QUESTION, search=["AMOUNT_UNIT"])
        results, problems = self.evaluate(question)
        self.assertEqual(results, [])
        self.assertIn("units.py:1", problems[0])
        self.assertIn("hits_checked", problems[0])
        results, problems = self.evaluate(dict(question, hits_checked="It names the unit, not the vendor's."))
        self.assertEqual((problems, results[0]["code_verdict"]), ([], "changes required"))

    def test_hits_checked_before_any_search_is_not_enough(self):
        _, problems = self.evaluate(dict(QUESTION, search=["AMOUNT_UNIT"], hits_checked="none"))
        self.assertTrue(problems)

    def test_a_term_searched_with_the_snapshot_command_counts(self):
        with mock.patch.object(sys, "stdout", mock.Mock(buffer=io.BytesIO())):
            self.assertEqual(snapshot_cli.main(["search", str(self.out), "AMOUNT_UNIT"]), 0)
        _, problems = self.evaluate(dict(QUESTION, search=["AMOUNT_UNIT"], hits_checked="names the unit"))
        self.assertEqual(problems, [])

    def test_a_question_without_matches_is_accepted_at_once(self):
        results, problems = self.evaluate(dict(QUESTION, search=["vendor_status_table"]))
        self.assertEqual((problems, results[0]["merge"]), ([], "held"))

    def test_the_command_prints_the_block_for_a_read_only_review(self):
        review = self.root / "review.json"
        review.write_text(json.dumps({"rounds": [{"snapshot": str(self.out), "relies_on": [], "items": [ADVISORY]}]}),
                          encoding="utf-8")
        buffer = io.BytesIO()
        with mock.patch.object(sys, "stdout", mock.Mock(buffer=buffer)):
            self.assertEqual(verdict_cli.main(["--input", str(review)]), 0)
        text = buffer.getvalue().decode("utf-8")
        self.assertIn("Code verdict: approve\n", text)
        self.assertIn("Ready to merge: no", text)
        self.assertIn("Not blocking:\n- Name is vague", text)
        review.write_text(json.dumps({"rounds": [{"snapshot": str(self.out), "relies_on": [], "items": [{"type": "x"}]}]}),
                          encoding="utf-8")
        buffer.seek(0)
        buffer.truncate()
        with mock.patch.object(sys, "stdout", mock.Mock(buffer=buffer)):
            self.assertEqual(verdict_cli.main(["--input", str(review)]), 2)
        self.assertIn("REFUSED", buffer.getvalue().decode("utf-8"))


class DependencyFake(Fake):
    def __init__(self, dependency="opened", **kwargs):
        super().__init__(**kwargs)
        self.dependency = dependency

    def request(self, method, path, params=None, body=None):
        if method == "GET" and path.endswith("group%2Flib/merge_requests/7"):
            if self.dependency is None:
                raise gitlab.TransportError("forbidden", 403)
            return json.dumps({"state": self.dependency}).encode()
        if method == "GET" and path.endswith("/search"):
            return b"[]"
        return super().request(method, path, params, body)


class MergedResults(Base):
    """A merged-results pipeline runs on a temporary merge commit, not on the head."""

    def merge_of(self, parents, ref="refs/merge-requests/5/merge"):
        class Provider(DependencyFake):
            def request(fake, method, path, params=None, body=None):
                if path.endswith("/repository/commits/" + "9" * 40):
                    return json.dumps({"parent_ids": parents}).encode()
                if path.endswith("/approvals"):
                    return b'{"approvals_left": 0}'
                data = super().request(method, path, params, body)
                if path.endswith("merge_requests/5"):
                    pipeline = {"id": None, "status": "success", "sha": "9" * 40, "ref": ref}
                    data = json.dumps(dict(json.loads(data), head_pipeline=pipeline)).encode()
                return data

        fake = Provider()
        self.take(fake)
        results, problems = verdict.evaluate(
            [{"snapshot": str(self.out), "relies_on": [], "items": []}], lambda state: fake)
        self.assertEqual(problems, [])
        return results[0]["merge"]

    def test_it_counts_only_for_the_head_that_is_its_parent(self):
        self.assertEqual(self.merge_of(["t" * 40, HEAD]), "eligible")
        self.assertEqual(self.merge_of(["t" * 40, "0" * 40]), "unknown")
        self.assertEqual(self.merge_of([HEAD], ref="refs/heads/feature"), "unknown")


class PublishEnforces(Base):
    def setUp(self):
        super().setUp()
        self.fake = DependencyFake()
        self.take(self.fake)

    def send(self, *operations, **extra):
        return publish.publish(self.fake, self.out, self.ledger, dict({"operations": list(operations), "head": HEAD, "relies_on": []}, **extra))

    def test_approve_is_allowed_by_a_clean_result_even_with_approvals_left(self):
        self.grant("approve")
        lines, status = self.send({"kind": "approve"}, items=[ADVISORY])
        self.assertEqual((status, self.fake.writes[0][1]), (0, {"sha": HEAD}))

    def test_approve_is_refused_by_a_deciding_question_or_an_open_dependency(self):
        self.grant("approve")
        dependency = {"type": "dependency", "mr": "group/lib!7", "why": "calls lib's parse()"}
        for items in ([dict(QUESTION, search=["nothing_here"])], [dependency]):
            with self.assertRaisesRegex(ValidationError, "approve refused"):
                self.send({"kind": "approve"}, items=items)
        self.fake.dependency = None
        with self.assertRaisesRegex(ValidationError, "Merge after group/lib!7"):
            self.send({"kind": "approve"}, items=[dependency])
        self.assertEqual(self.fake.writes, [])
        self.fake.dependency = "merged"
        self.assertEqual(self.send({"kind": "approve"}, items=[dependency])[1], 0)

    def test_approve_without_items_or_with_a_typed_verdict_is_refused(self):
        self.grant("approve")
        with self.assertRaisesRegex(ValidationError, "typed"):
            self.send({"kind": "approve"}, code_verdict="approve")
        with self.assertRaisesRegex(ValidationError, "is not what the items give"):
            self.send({"kind": "approve"}, items=[DEFECT], code_verdict="approve")
        self.assertEqual(self.fake.writes, [])

    def test_an_open_fact_may_wait_for_a_dependency_until_it_is_merged(self):
        dependency = {"type": "dependency", "mr": "group/lib!7", "why": "calls lib's parse()"}

        def evaluate(number, items=(ADVISORY, dependency)):
            fact = {"fact": "parse() returns cents", "status": "open", "item": number}
            return verdict.evaluate([{"snapshot": str(self.out), "relies_on": [fact], "items": list(items)}],
                                    lambda state: self.fake)
        results, problems = evaluate(2)
        self.assertEqual((problems, results[0]["merge"], results[0]["approve_allowed"]), ([], "held", False))
        shown = "- parse() returns cents (waits for group/lib!7)"
        self.assertIn("Not settled, waits for a dependency:\n" + shown, verdict.render(results[0]))
        batch = {"_result": results[0], "items": [ADVISORY, dependency]}
        self.assertIn("**Not settled, waits for a dependency**\n" + shown, publish.summary_body(True, batch, "a" * 40))
        settled = dict(batch, _result=dict(results[0], open_facts=[]))
        self.assertNotIn("Not settled", publish.summary_body(True, settled, "a" * 40) + verdict.render(settled["_result"]))
        self.assertNotEqual(*(publish.summary_identity(True, b, "a" * 40) for b in (batch, settled)))
        for number in (1, 0, 3, -1, True, "2", None):
            self.assertIn("it is open", "".join(evaluate(number)[1]), number)
        self.fake.dependency = "merged"
        self.assertIn("can no longer wait", "".join(evaluate(2)[1]))

    def test_a_low_defect_refuses_approval_only_when_it_blocks(self):
        self.grant("approve", "inline-discussion", "top-level-note")
        low = dict(DEFECT, severity="Low")
        with self.assertRaisesRegex(ValidationError, "approve refused: code verdict is changes required"):
            self.send({"kind": "approve"}, items=[dict(low, blocks_merge=False)])
        with self.assertRaisesRegex(ValidationError, "does not block"):
            self.send({"kind": "inline-discussion", "item": 1}, items=[dict(low, blocks=False)])
        self.assertEqual(self.fake.writes, [])
        lines, status = self.send({"kind": "top-level-note", "summary": True}, {"kind": "approve"},
                                  items=[dict(low, blocks=False)], code_verdict="approve with comments")
        self.assertEqual(status, 0, lines)
        self.assertIn("**Code review: approve with comments**", self.fake.writes[0][1]["body"])
        self.assertTrue(self.fake.writes[-1][0].endswith("/approve"))

    def test_new_provider_facts_alone_do_not_post_a_second_summary(self):
        self.grant("top-level-note")
        note = {"kind": "top-level-note", "summary": True}
        self.send(note, items=[DEFECT])
        self.fake.discussions.append({"id": "other", "notes": [
            {"id": 1, "body": "please rename", "resolvable": True, "resolved": False}]})
        self.take(self.fake)
        lines, status = self.send(note, items=[DEFECT])
        self.assertEqual((status, len(self.fake.writes)), (0, 1))

    def test_a_write_that_keeps_failing_stops_after_three_attempts(self):
        self.grant("top-level-note")
        note = {"kind": "top-level-note", "summary": True}
        for _ in range(3):
            self.fake.fail = gitlab.TransportError("down", 502)
            self.assertEqual(self.send(note, items=[])[1], 5)
        with self.assertRaisesRegex(ValidationError, "failed 3 times"):
            self.send(note, items=[])
        self.assertEqual(self.fake.writes, [])

    def test_a_resolve_is_sent_again_after_a_reopen(self):
        self.grant("resolve", "reopen")
        self.fake.discussions.append({"id": "t1", "notes": [
            {"id": 1, "body": "x", "resolvable": True, "resolved": False,
             "position": {"new_path": "src/f0.py", "new_line": 2, "head_sha": "a" * 40}}]})
        self.fake.raw[("src/f0.py", "a" * 40)] = b"keep\nold\ntail\n"
        self.take(self.fake)
        for kind in ("resolve", "reopen", "resolve"):
            self.assertEqual(self.send({"kind": kind, "thread": "T1", "reason": "fixed", **SEEN}, items=[])[1], 0)
        self.assertEqual([path.rsplit("=", 1)[1] for path, _ in self.fake.writes], ["true", "false", "true"])
        self.send({"kind": "resolve", "thread": "T1", "reason": "fixed", **SEEN}, items=[])
        self.assertEqual(len(self.fake.writes), 3)

    def test_threads_raise_items_and_the_note_is_computed(self):
        self.grant("inline-discussion", "top-level-note")
        dependency = {"type": "dependency", "mr": "group/lib!7", "why": "calls lib's parse()"}
        items = [DEFECT, ADVISORY, dependency]
        with self.assertRaisesRegex(ValidationError, "give \"item\": N"):
            self.send(dict(DEFECT, kind="inline-discussion"), items=items)
        with self.assertRaisesRegex(ValidationError, "only a defect or a question"):
            self.send({"kind": "inline-discussion", "item": 2}, items=items)
        with self.assertRaisesRegex(ValidationError, "computed from the items"):
            self.send({"kind": "top-level-note", "summary": {"merge": "eligible"}}, items=items)
        lines, status = self.send({"kind": "inline-discussion", "item": 1},
                                  {"kind": "top-level-note", "summary": {"notes": ["Thanks."]}}, items=items)
        self.assertEqual(status, 0)
        thread, note = self.fake.writes[0][1]["body"], self.fake.writes[1][1]["body"]
        self.assertTrue(thread.startswith("**High: Retry never stops**"))
        self.assertEqual(self.fake.writes[0][1]["position"]["new_line"], 3)
        self.assertIn("**Code review: do not approve**", note)
        self.assertIn("**Merge: held**", note)
        self.assertIn("- Merge after group/lib!7. Why: calls lib's parse() (group/lib!7 is opened).", note)
        self.assertIn("**Not blocking**\n- Name is vague: Behaviour is right.", note)
        self.assertIn("**Notes**\n- Thanks.", note)
        with self.assertRaisesRegex(ValidationError, '"summary": true'):
            self.send({"kind": "top-level-note", "body": "Merge: eligible"}, items=items)


class ApprovingFake(DependencyFake):
    """One approval is required, and this review's approval is it."""

    def request(self, method, path, params=None, body=None):
        if method == "GET" and path.endswith("/approvals") and any(p.endswith("/approve") for p, _ in self.writes):
            return b'{"approvals_left": 0}'
        return super().request(method, path, params, body)


class PublishCommand(Base):
    def run_main(self, document, *arguments):
        path = self.root / "review.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        buffer = io.BytesIO()
        with mock.patch.object(publish, "connect", lambda *a, **k: self.fake), \
                mock.patch.object(sys, "stdout", mock.Mock(buffer=buffer)):
            status = publish.main(["--input", str(path), "--ledger", str(self.ledger), *arguments])
        return status, buffer.getvalue().decode("utf-8")

    def setUp(self):
        super().setUp()
        self.fake = DependencyFake()
        self.take(self.fake)

    def test_several_merge_requests_need_a_stated_merge_order(self):
        other = self.root / "other"
        snapshot.fetch(self.fake, "group/app!6", other)
        self.finished(other)
        rounds = [{"snapshot": str(self.out), "relies_on": [], "items": []}, {"snapshot": str(other), "relies_on": [], "items": []}]
        status, text = self.run_main({"rounds": rounds})
        self.assertEqual(status, 2)
        self.assertIn("no merge order", text)
        rounds[0]["order"] = "Neither uses anything the other adds."
        self.assertEqual(self.run_main({"rounds": rounds})[0], 0)

    def test_a_refused_item_cannot_simply_be_removed(self):
        waiting = dict(ADVISORY, title="Basis", not_blocking_because="Revisit when the bank publishes section 4.")
        self.assertEqual(self.run_main({"rounds": [{"snapshot": str(self.out), "relies_on": [], "items": [waiting]}]})[0], 2)
        status, text = self.run_main({"rounds": [{"snapshot": str(self.out), "relies_on": [], "items": []}]})
        self.assertEqual(status, 2)
        self.assertIn("removing it does not settle it", text)
        settled = dict(waiting, override="docs/bank.md section 4 already fixes the basis.")
        self.assertEqual(self.run_main({"rounds": [{"snapshot": str(self.out), "relies_on": [], "items": [settled]}]})[0], 0)

    def test_a_refusal_ends_with_the_code_it_was_about(self):
        waiting = dict(ADVISORY, title="Basis", not_blocking_because="Revisit when the bank publishes section 4.")
        clean = {"snapshot": str(self.out), "relies_on": [], "items": []}
        self.assertEqual(self.run_main({"rounds": [dict(clean, items=[waiting])]})[0], 2)
        self.fake.head = "c" * 40
        self.take(self.fake)
        status, text = self.run_main({"rounds": [dict(clean, head=self.fake.head)]})
        self.assertNotIn("removing it does not settle it", text)
        self.assertEqual(status, 0, text)

    def test_rounds_are_one_group_and_the_block_comes_first(self):
        other = self.root / "other"
        snapshot.fetch(self.fake, "group/app!6", other)
        self.finished(other)
        dependency = {"type": "dependency", "mr": "group/lib!7", "why": "calls lib's parse()"}
        status, text = self.run_main({"rounds": [
            {"snapshot": str(self.out), "relies_on": [], "items": []},
            {"snapshot": str(other), "relies_on": [], "items": [dependency]}]})
        self.assertEqual(status, 0)
        first = text.split("== ")[1]
        self.assertIn("Code verdict: approve", first)
        self.assertIn("Group waits for group/app!6", first)
        self.assertIn("nothing to send", first)
        self.assertEqual(self.fake.writes, [])

    def test_a_quick_action_in_a_later_round_stops_the_earlier_ones(self):
        other = self.root / "other"
        snapshot.fetch(self.fake, "group/app!6", other)
        self.finished(other)
        self.grant("top-level-note")
        with mock.patch.object(sys, "stderr", io.StringIO()) as error:
            status, _ = self.run_main({"rounds": [
                {"snapshot": str(self.out), "head": HEAD, "relies_on": [], "order": "Independent.", "items": [],
                 "operations": [{"kind": "top-level-note", "summary": True}]},
                {"snapshot": str(other), "head": HEAD, "relies_on": [], "items": [dict(DEFECT, fix="Then run:\n/approve")],
                 "operations": [{"kind": "inline-discussion", "item": 1}],
                 "grant": {"operations": ["inline-discussion"], "source": "user said post"}}]})
        self.assertEqual((status, self.fake.writes), (2, []))
        self.assertIn("quick action", error.getvalue())

    def test_the_result_is_read_again_after_this_reviews_approval(self):
        self.fake = ApprovingFake()
        self.take(self.fake)
        self.grant("top-level-note", "approve")
        status, text = self.run_main({"rounds": [{"snapshot": str(self.out), "head": HEAD, "relies_on": [], "items": [], "operations": [
            {"kind": "top-level-note", "summary": True}, {"kind": "approve"}]}]})
        self.assertEqual(status, 0, text)
        self.assertIn("Ready to merge: yes", text)
        self.assertNotIn("approval still needed", text)
        self.assertIn("1 approval still needed (before this review's approval)", self.fake.writes[0][1]["body"])

    def refused(self, document, *arguments):
        with mock.patch.object(sys, "stderr", io.StringIO()) as error:
            status, text = self.run_main(document, *arguments)
        self.assertEqual((status, self.fake.writes), (2, []), text)
        return text + error.getvalue()

    def test_a_write_is_bound_to_what_was_reviewed(self):
        other = self.root / "other"
        snapshot.fetch(self.fake, "group/app!5", other)
        self.finished(other)
        self.grant("top-level-note")
        note = {"snapshot": str(self.out), "head": HEAD, "relies_on": [], "items": [],
                "operations": [{"kind": "top-level-note", "summary": True}]}
        self.assertIn("--snapshot", self.refused(note, "--snapshot", str(other)))
        self.assertIn("same merge request", self.refused(
            {"rounds": [note, dict(note, snapshot=str(other), order="Independent.", items=[DEFECT])]}))
        self.assertIn("--host", self.refused(note, "--host", "gitlab.other.test"))
        for head in (None, "a" * 40, HEAD[:5]):
            text = self.refused(dict(note, head=head))
            self.assertIn('"head"', text)
            self.assertNotIn(HEAD, text)
        for kind in ("reply", "resolve", "reopen"):
            untyped = {"snapshot": str(self.out), "operations": [{"kind": kind, "thread": "T1", "body": "Ship it."}]}
            self.assertIn('needs "items"', self.refused(untyped))
        forged = self.run_main({"snapshot": str(self.out), "_result": {"code_verdict": "approve"}})
        self.assertNotIn("RESULT", forged[1])
        self.assertEqual(self.run_main(note, "--snapshot", str(self.out), "--host", "https://GITLAB.TEST")[0], 0)

    def test_a_note_without_items_is_refused(self):
        self.grant("top-level-note")
        with mock.patch.object(sys, "stderr", io.StringIO()) as error:
            status, _ = self.run_main({"snapshot": str(self.out),
                                       "operations": [{"kind": "top-level-note", "body": "Merge: eligible"}]})
        self.assertEqual((status, self.fake.writes), (2, []))
        self.assertIn('needs "items"', error.getvalue())


if __name__ == "__main__":
    unittest.main()
