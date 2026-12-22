"""Scoped authority, stale revisions, partial success, concurrent reviewers, evidence reuse."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import validate_publication as guard  # noqa: E402
from reviewlib.models import ValidationError  # noqa: E402

HEAD = "a" * 40
MOVED = "b" * 40


def request(**overrides):
    data = {
        "schema_version": 1, "operation_id": "op-1", "idempotency_key": "key-1",
        "operation": "top-level-note", "body": "Looks fine.", "target": {"repository": "group/app", "merge_request": "12"},
        "snapshot": {"head_sha": HEAD, "diff_version": "1"},
        "remote": {"head_sha": HEAD, "diff_version": "1", "mergeability": "mergeable"},
    }
    data.update(overrides)
    return data


def grant(**overrides):
    data = {
        "schema_version": 1, "grant_id": "g1", "repository": "group/app", "merge_requests": ["12"],
        "operations": ["top-level-note", "inline-discussion"], "source": "you may post on !12",
    }
    data.update(overrides)
    return data


class Workspace(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ledger = self.root / "ledger.json"
        approval = mock.patch.dict(os.environ, {"MERGE_SENTINEL_APPROVAL": "allow"})  # the scripts inherit it
        approval.start()
        self.addCleanup(approval.stop)

    def tearDown(self):
        self.temp.cleanup()

    def call(self, script, command, document=None, *extra):
        arguments = [sys.executable, str(SCRIPTS / script), command]
        if document is not None:
            path = self.root / "input.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            arguments += ["--input", str(path)]
        arguments += list(extra)
        done = subprocess.run(arguments, capture_output=True, text=True)
        value = json.loads(done.stdout) if done.returncode == 0 and done.stdout.strip() else None
        return done.returncode, value, done.stderr

    def publication(self, command, document=None):
        return self.call("validate_publication.py", command, document, "--ledger", str(self.ledger))

    def entries(self):
        return json.loads(self.ledger.read_text(encoding="utf-8"))["operations"]


class ScopedAuthority(Workspace):
    def test_grant_persists_for_later_requests_in_scope(self):
        self.assertEqual(self.publication("grant", grant())[0], 0)
        for number in ("1", "2"):
            code, result, error = self.publication(
                "validate", request(operation_id=number, idempotency_key=number))
            self.assertEqual(code, 0, error)
            self.assertEqual(result["grant_id"], "g1")

    def test_grant_does_not_extend_to_other_scope(self):
        self.publication("grant", grant())
        for changed in (
            {"target": {"repository": "group/app", "merge_request": "13"}},
            {"target": {"repository": "group/other", "merge_request": "12"}},
            {"operation": "reply"},
        ):
            code, _, error = self.publication("validate", request(**changed))
            self.assertEqual(code, 2, changed)
            self.assertIn("no grant covers", error)

    def test_legacy_authority_string_cannot_widen_a_grant(self):
        self.publication("grant", grant())
        code, _, _ = self.publication("validate", request(operation="reply", authority="reply"))
        self.assertEqual(code, 2)

    def test_a_request_without_a_target_is_refused(self):
        document = request(authority="top-level-note")
        del document["target"]
        code, _, error = self.publication("validate", document)
        self.assertEqual(code, 2)
        self.assertIn("target", error)

    def test_a_body_with_a_quick_action_is_refused_and_reserves_nothing(self):
        self.publication("grant", grant())
        document = request(body="Looks fine.\n/approve")
        code, _, error = self.publication("validate", document)
        self.assertEqual(code, 2)
        self.assertIn("quick action", error)
        self.assertEqual(self.entries(), {})
        self.assertEqual(self.publication("validate", request(body="Run `/approve` yourself."))[0], 0)

    def test_a_connector_note_without_its_text_is_refused_and_reserves_nothing(self):
        self.publication("grant", grant(operations=["top-level-note", "reply", "inline-discussion"]))
        missing = request()
        del missing["body"]
        batch = dict(request(), operations=[{"operation_id": "n", "idempotency_key": "n",
                                             "operation": "top-level-note"}])
        bad = [request(body=body) for body in ("", "  \n", ["/approve"], {"text": "/approve"}, None, 0)]
        for document in [missing, batch, request(operation="reply", body="")] + bad:
            code, _, error = self.publication("validate", document)
            self.assertEqual(code, 2, document)
            self.assertIn("body", error)
        self.assertEqual(self.entries() if self.ledger.exists() else {}, {})
        ledger = {"schema_version": 1, "revision": 0, "operations": {}}
        guard.add_grant(grant(), ledger)
        with self.assertRaisesRegex(ValidationError, "body"):
            guard.validate_document(request(body=["/approve"]), ledger)

    def test_a_connector_write_never_approves(self):
        self.publication("grant", grant(operations=["approve", "top-level-note"]))
        approve = request(operation="approve", code_verdict="approve", operation_id="a", idempotency_key="a")
        note = {"operation_id": "n", "idempotency_key": "n", "operation": "top-level-note", "body": "ok"}
        batch = dict(request(), operations=[note, {"operation_id": "a", "idempotency_key": "a",
                                                  "operation": "approve"}])
        with mock.patch.dict(os.environ, {"MERGE_SENTINEL_APPROVAL": "allow"}):
            for document in (approve, batch):
                code, _, error = self.publication("validate", document)
                self.assertEqual(code, 2)
                self.assertIn("approval refused: a connector write", error)
        self.assertEqual(self.entries() if self.ledger.exists() else {}, {})

    def test_approval_through_the_script_is_refused_unless_it_is_turned_on(self):
        ledger = {"schema_version": 1, "revision": 0, "operations": {}}
        guard.add_grant(grant(operations=["approve"]), ledger)
        document = request(operation="approve")
        for env in ({"MERGE_SENTINEL_APPROVAL": ""}, {"MERGE_SENTINEL_REVIEW_ONLY": "1"}):
            with mock.patch.dict(os.environ, env), self.assertRaises(ValidationError) as raised:
                guard.validate_document(document, ledger)
            self.assertIn("approval refused: review-only", str(raised.exception))
            self.assertNotIn("MERGE_SENTINEL_APPROVAL", str(raised.exception))
        with mock.patch.dict(os.environ, {"MERGE_SENTINEL_APPROVAL": "allow"}):
            self.assertTrue(guard.validate_document(document, ledger)[0]["valid"])

    def test_pinned_revision_condition_expires_with_the_head(self):
        self.publication("grant", grant(head_sha=HEAD))
        moved = {"head_sha": MOVED, "diff_version": "2", "mergeability": "mergeable"}
        snapshot = {"head_sha": MOVED, "diff_version": "2"}
        self.assertEqual(self.publication("validate", request())[0], 0)
        code, _, _ = self.publication(
            "validate", request(idempotency_key="2", snapshot=snapshot, remote=moved))
        self.assertEqual(code, 2)

    def test_revoked_grant_is_refused(self):
        self.publication("grant", grant())
        self.assertEqual(self.publication("revoke", {"schema_version": 1, "grant_id": "g1"})[0], 0)
        self.assertEqual(self.publication("validate", request())[0], 2)

    def test_wildcard_scope_is_refused(self):
        for changed in ({"merge_requests": ["*"]}, {"repository": "*"}, {"operations": ["*"]},
                        {"merge_requests": []}, {"source": ""}):
            self.assertEqual(self.publication("grant", grant(**changed))[0], 2, changed)


class PartialSuccess(Workspace):
    def batch(self):
        document = request()
        del document["operation_id"], document["idempotency_key"], document["operation"]
        document["operations"] = [
            {"operation_id": "a", "idempotency_key": "a", "operation": "top-level-note", "body": "one"},
            {"operation_id": "b", "idempotency_key": "b", "operation": "top-level-note", "body": "two"},
        ]
        return document

    def test_batch_validates_in_one_call_and_is_atomic(self):
        self.publication("grant", grant())
        code, result, error = self.publication("validate", self.batch())
        self.assertEqual(code, 0, error)
        self.assertEqual([item["next_action"] for item in result["results"]], ["attempt", "attempt"])
        bad = self.batch()
        bad["operations"][0].update(operation_id="c", idempotency_key="c")
        bad["operations"][1].update(operation_id="d", idempotency_key="d", operation="reply")
        self.assertEqual(self.publication("validate", bad)[0], 2)
        self.assertNotIn("c", self.entries())

    def test_uncertain_write_is_never_repeated_until_read_back(self):
        self.publication("grant", grant())
        self.publication("validate", self.batch())
        code, _, error = self.publication("record", {"schema_version": 1, "results": [
            {"idempotency_key": "a", "state": "confirmed", "remote_object_id": "n1"},
            {"idempotency_key": "b", "state": "uncertain", "last_error": "502"}]})
        self.assertEqual(code, 0, error)
        self.assertEqual(self.publication("validate", request(operation_id="b", idempotency_key="b"))[0], 2)
        code, result, _ = self.publication("status")
        self.assertEqual([item["idempotency_key"] for item in result["unresolved"]], ["b"])
        self.publication("record", {"schema_version": 1, "results": [
            {"idempotency_key": "b", "state": "confirmed", "remote_object_id": "n2"}]})
        code, result, _ = self.publication("validate", request(operation_id="b", idempotency_key="b"))
        self.assertEqual(result["next_action"], "skip")

    def test_confirmation_needs_a_remote_object_and_is_final(self):
        self.publication("grant", grant())
        self.publication("validate", request())
        record = {"schema_version": 1, "results": [{"idempotency_key": "key-1", "state": "confirmed"}]}
        self.assertEqual(self.publication("record", record)[0], 2)
        record["results"][0]["remote_object_id"] = "n1"
        self.assertEqual(self.publication("record", record)[0], 0)
        record["results"][0]["state"] = "failed"
        self.assertEqual(self.publication("record", record)[0], 2)

    def test_key_cannot_be_reused_for_another_merge_request(self):
        self.publication("grant", grant(merge_requests=["12", "13"]))
        self.publication("validate", request())
        other = request(target={"repository": "group/app", "merge_request": "13"})
        self.assertEqual(self.publication("validate", other)[0], 2)


class ConcurrentReviewers(Workspace):
    def test_finding_already_on_the_remote_is_skipped(self):
        self.publication("grant", grant())
        document = request(finding_fingerprint="f" * 24)
        document["remote"]["existing_fingerprints"] = ["f" * 24]
        code, result, error = self.publication("validate", document)
        self.assertEqual(code, 0, error)
        self.assertEqual((result["next_action"], result["reasons"]), ("skip", ["already-raised"]))

    def test_abandoned_lock_does_not_block_forever(self):
        self.publication("grant", grant())
        lock = self.ledger.with_name(self.ledger.name + ".lock")
        lock.write_text("", encoding="utf-8")
        self.assertEqual(self.publication("validate", request())[0], 4)
        old = time.time() - 3600
        os.utime(lock, (old, old))
        self.assertEqual(self.publication("validate", request())[0], 0)


class FingerprintsAndEvidence(Workspace):
    def test_normalize_finding_issues_the_fingerprint(self):
        candidate = {"schema_version": 1, "path": "a\\b.py", "invariant": " Scope  By Account "}
        code, result, error = self.call("review_state.py", "normalize-finding", candidate)
        self.assertEqual(code, 0, error)
        again = self.call("review_state.py", "normalize-finding",
                          dict(candidate, path="a/b.py", invariant="scope by account"))[1]
        self.assertEqual(result["fingerprint"], again["fingerprint"])
        self.assertEqual(len(result["fingerprint"]), 24)

    def test_evidence_is_reused_until_a_dependency_changes(self):
        state = self.root / "evidence.json"
        first = {"schema_version": 1, "current": {"a.py": "1", "b.py": "1", "policy": "p1"},
                 "record": [{"key": "guard", "conclusion": "disproven", "depends": ["a.py", "policy"]},
                            {"key": "caller", "conclusion": "proven", "depends": ["b.py"]}]}
        code, result, error = self.call("review_state.py", "reconcile", first, "--state", str(state))
        self.assertEqual(code, 0, error)
        second = {"schema_version": 1, "current": {"a.py": "1", "b.py": "2", "policy": "p1"}}
        result = self.call("review_state.py", "reconcile", second, "--state", str(state))[1]
        self.assertEqual([item["key"] for item in result["reusable"]], ["guard"])
        self.assertEqual(result["invalidated"], [{"key": "caller", "changed": ["b.py"]}])
        third = {"schema_version": 1, "current": {"b.py": "2", "policy": "p1"}}
        result = self.call("review_state.py", "reconcile", third, "--state", str(state))[1]
        self.assertEqual(result["invalidated"][0], {"key": "guard", "changed": ["a.py"]})


class ReviewRegressions(Workspace):
    def test_targeted_request_needs_a_grant_even_on_a_fresh_ledger(self):
        document = request(operation="approve", authority="approve", code_verdict="approve")
        self.assertEqual(self.publication("validate", document)[0], 2)

    def test_unrecorded_attempt_is_not_offered_again(self):
        self.publication("grant", grant())
        self.assertEqual(self.publication("validate", request())[1]["next_action"], "attempt")
        code, _, error = self.publication("validate", request())
        self.assertEqual(code, 2)
        self.assertIn("read the remote", error)

    def test_retry_after_failure_reserves_the_write_again(self):
        self.publication("grant", grant())
        self.publication("validate", request())
        self.publication("record", {"schema_version": 1, "results": [
            {"idempotency_key": "key-1", "state": "failed"}]})
        self.assertEqual(self.publication("validate", request())[1]["next_action"], "attempt")
        self.assertEqual(self.publication("validate", request())[0], 2)

    def test_batch_rejects_repeated_keys_and_findings(self):
        self.publication("grant", grant())
        base = request()
        del base["operation_id"], base["idempotency_key"], base["operation"]
        for items in (
            [{"operation_id": "a", "idempotency_key": "k", "operation": "top-level-note", "body": "ok"}] * 2,
            [{"operation_id": x, "idempotency_key": x, "operation": "top-level-note", "body": "ok",
              "finding_fingerprint": "f" * 24} for x in ("a", "b")],
        ):
            self.assertEqual(self.publication("validate", dict(base, operations=items))[0], 2)
        self.assertEqual(self.entries() if self.ledger.exists() else {}, {})

    def test_key_cannot_change_operation(self):
        self.publication("grant", grant())
        self.publication("validate", request())
        self.publication("record", {"schema_version": 1, "results": [
            {"idempotency_key": "key-1", "state": "failed"}]})
        other = request(operation="inline-discussion", position={
            "base_sha": HEAD, "start_sha": HEAD, "head_sha": HEAD, "path": "a.py",
            "new_line": 1, "commentable": True})
        self.assertEqual(self.publication("validate", other)[0], 2)

    def test_confirmed_object_id_is_not_overwritten(self):
        self.publication("grant", grant())
        self.publication("validate", request())
        result = {"idempotency_key": "key-1", "state": "confirmed", "remote_object_id": "n1"}
        self.assertEqual(self.publication("record", {"schema_version": 1, "results": [result]})[0], 0)
        result["remote_object_id"] = "n2"
        self.assertEqual(self.publication("record", {"schema_version": 1, "results": [result]})[0], 2)

    def test_grant_conditions_must_be_met(self):
        self.publication("grant", grant(conditions=["pipeline passed"]))
        self.assertEqual(self.publication("validate", request())[0], 2)
        met = request(conditions_met=["pipeline passed"])
        self.assertEqual(self.publication("validate", met)[0], 0)

    def test_policy_change_invalidates_every_conclusion(self):
        state = self.root / "evidence.json"
        first = {"schema_version": 1, "current": {"a.py": "1", "policy": "p1"},
                 "record": [{"key": "guard", "conclusion": "disproven", "depends": ["a.py"]}]}
        self.call("review_state.py", "reconcile", first, "--state", str(state))
        second = {"schema_version": 1, "current": {"a.py": "1", "policy": "p2"}}
        result = self.call("review_state.py", "reconcile", second, "--state", str(state))[1]
        self.assertEqual(result["invalidated"], [{"key": "guard", "changed": ["policy"]}])

    def test_lock_owner_does_not_remove_another_owners_lock(self):
        sys.path.insert(0, str(SCRIPTS))
        from reviewlib.models import file_lock

        target = self.root / "state.json"
        lock = self.root / "state.json.lock"
        with file_lock(target):
            lock.write_text("someone-else", encoding="utf-8")
        self.assertTrue(lock.exists())


if __name__ == "__main__":
    unittest.main()
