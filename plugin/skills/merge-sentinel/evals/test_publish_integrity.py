"""Writes stop when the review goes stale, threads close on evidence, approval waits for both."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import publish  # noqa: E402
import test_snapshot as ts  # noqa: E402  (the module, so that its test classes do not run here twice)
import test_verdict as tv  # noqa: E402
from reviewlib import basis, gitlab, shown, snapshot, sources  # noqa: E402
from validate_publication import ValidationError, revoke_grant  # noqa: E402

HEAD = ts.HEAD
PUSHED = "c" * 40
POLICY = (".merge-sentinel/policy.md", "main")
DEV = {"id": "h1", "notes": [{"id": 5, "body": "Please name the retry limit.", "author": {"username": "dev"},
                              "resolvable": True, "resolved": False,
                              "position": {"new_path": "src/f0.py", "new_line": 2}}]}
ALL = ("reply", "top-level-note", "approve")
BATCH = ({"kind": "reply", "thread": "h1", "body": "Named in the last commit."},
         {"kind": "top-level-note", "summary": True}, {"kind": "approve"})


def after(fake, writes, change):
    """change happens once the given number of writes has reached the server."""
    real = fake._apply

    def apply(path, body):
        answer = real(path, body)
        if len(fake.writes) == writes:
            change()
        return answer

    fake._apply = apply


class MidBatch(ts.Base):
    def setUp(self):
        super().setUp()
        self.fake = ts.Fake(notes=[json.loads(json.dumps(DEV))])
        self.fake.raw[POLICY] = b"## Do not flag\n- Generated clients.\n"
        self.take(self.fake)
        self.grant(*ALL)

    def run_batch(self):
        return self.send(self.fake, *BATCH, items=[], relies_on=[])

    def stopped(self, written, why):
        lines, status = self.run_batch()
        text = "\n".join(lines)
        self.assertEqual((status, len(self.fake.writes)), (5, written), text)
        for label in ("reply h1", "top-level-note", "approve")[written:]:
            self.assertIn(f"NOT SENT {label}", text)
        for label in ("reply h1", "top-level-note", "approve")[:written]:
            self.assertIn(f"confirmed {label}", text)
        self.assertIn(why, text)
        self.assertIn(f"STOPPED: {written} written, {3 - written} not sent", text)
        states = [e["state"] for e in json.loads(self.ledger.read_text(encoding="utf-8"))["operations"].values()]
        self.assertEqual((states.count("confirmed"), states.count("failed")), (written, 3 - written), states)

    def test_the_whole_batch_is_sent_while_nothing_moves(self):
        lines, status = self.run_batch()
        self.assertEqual((status, len(self.fake.writes)), (0, 3), lines)
        self.assertTrue(self.fake.writes[-1][0].endswith("/approve"))

    def test_a_push_between_writes_stops_every_later_write(self):
        for written in (1, 2):
            with self.subTest(written=written):
                self.setUp()
                after(self.fake, written, lambda: setattr(self.fake, "head", PUSHED))
                self.stopped(written, "stale head")

    def test_a_policy_edit_between_writes_stops_every_later_write(self):
        for written in (1, 2):
            with self.subTest(written=written):
                self.setUp()
                after(self.fake, written, lambda: self.fake.raw.update({POLICY: b"## Merge gates\n- Sign-off\n"}))
                self.stopped(written, "policy changed")

    def test_a_push_after_the_first_check_stops_the_first_write(self):
        real = self.fake.request

        def request(method, path, params=None, body=None):
            data = real(method, path, params, body)
            if method == "GET" and path.endswith("/discussions"):
                self.fake.head = PUSHED
            return data

        self.fake.request = request
        self.stopped(0, "stale head")

    def test_an_unreadable_merge_request_stops_the_batch(self):
        def fail():
            real = self.fake.request

            def request(method, path, params=None, body=None):
                if method == "GET" and path.endswith("/merge_requests/5"):
                    raise gitlab.TransportError("gateway", 502)
                return real(method, path, params, body)

            self.fake.request = request

        after(self.fake, 1, fail)
        self.stopped(1, "gateway")

    def test_new_words_of_the_change_between_writes_stop_every_later_write(self):
        for field, value in (("description", "see group/lib!7\n\nMust also keep an audit record."),
                             ("title", "T ABC-12 and audit")):
            for written in (1, 2):
                with self.subTest(field=field, written=written):
                    self.setUp()
                    after(self.fake, written, lambda: self.fake.info.update({field: value}))
                    self.stopped(written, f"the {field} changed")

    def test_marking_the_title_draft_is_not_a_change_of_its_words(self):
        self.fake.info["title"] = "Draft: T ABC-12"
        lines, status = self.run_batch()
        self.assertEqual((status, len(self.fake.writes)), (0, 3), lines)

    def test_a_description_edited_before_publishing_sends_nothing(self):
        self.fake.info["description"] = "Must also keep an audit record."
        with self.assertRaisesRegex(ValidationError, "the description changed"):
            self.run_batch()
        self.assertEqual(self.fake.writes, [])

    def test_labels_are_read_and_a_change_of_them_holds_the_approval(self):
        self.fake.info["labels"] = ["needs-security-review"]
        self.take(self.fake)
        self.assertIn("needs-security-review", "\n".join(snapshot.index(self.out)))
        after(self.fake, 1, lambda: self.fake.info.update(labels=["do-not-merge"]))
        self.held("the labels changed")

    def test_a_cited_requirement_changing_on_the_target_branch_stops_every_later_write(self):
        self.fake.info["description"] = "Implements docs/spec.md"
        self.fake.raw.update({("docs/spec.md", HEAD): b"Retry 3 times.\n", ("docs/spec.md", "main"): b"Retry 3 times.\n"})
        self.take(self.fake)
        sources.collect(self.out, self.fake)
        shown.remember(self.out, [source["key"] for source in sources.load(self.out)])
        after(self.fake, 1, lambda: self.fake.raw.update({("docs/spec.md", "main"): b"Retry 3 times and audit.\n"}))
        self.stopped(1, "docs/spec.md, which the change cites")

    def test_an_approval_says_which_tracker_it_did_not_read(self):
        lines, status = self.run_batch()
        self.assertEqual(status, 0, lines)
        self.assertIn("ABC-12", "\n".join(line for line in lines if "Not read or rechecked" in line))

    def test_a_document_the_policy_names_changing_stops_every_later_write(self):
        for written in (1, 2):
            with self.subTest(written=written):
                self.setUp()
                self.fake.raw.update({POLICY: b"## Sources\n- Follow docs/rules.md for every change.\n",
                                      ("docs/rules.md", "main"): b"Retries stop after 3.\n"})
                self.take(self.fake)
                after(self.fake, written, lambda: self.fake.raw.update(
                    {("docs/rules.md", "main"): b"Retries stop after 3. Every retry is audited.\n"}))
                self.stopped(written, "docs/rules.md, which the policy names")

    def held(self, why, sent=2):
        lines, status = self.run_batch()
        text = "\n".join(lines)
        self.assertEqual((status, len(self.fake.writes)), (2, sent), text)
        self.assertNotIn("/approve", " ".join(path for path, _ in self.fake.writes))
        self.assertIn(why, text)
        return text

    def test_words_of_another_person_that_the_review_did_not_read_hold_the_approval(self):
        comment = {"id": "n2", "notes": [{"id": 8, "body": "It must also be audited.", "author": {"username": "lead"},
                                          "resolvable": False}]}
        changes = {
            "new": lambda: self.fake.discussions.append(comment),
            "edited": lambda: self.fake.discussions[0]["notes"][0].update(body="Name the limit and audit it."),
            "deleted": lambda: self.fake.discussions[0]["notes"].clear(),
        }
        for name, change in changes.items():
            for written in (0, 1):
                with self.subTest(name, written=written):
                    self.setUp()
                    if written:
                        after(self.fake, written, change)
                    else:
                        change()  # before publishing
                    self.held("changed since the review read")

    def test_a_thread_of_another_person_opened_again_holds_the_approval(self):
        self.fake.discussions[0]["notes"][0]["resolved"] = True
        self.take(self.fake)
        after(self.fake, 1, lambda: self.fake.discussions[0]["notes"][0].update(resolved=False))
        self.held("changed since the review read")

    def test_system_notes_and_settled_threads_do_not_hold_the_approval(self):
        system = {"id": "s1", "notes": [{"id": 9, "body": "added 1 commit", "system": True,
                                         "author": {"username": "dev"}}]}
        after(self.fake, 1, lambda: (self.fake.discussions.append(system),
                                     self.fake.discussions[0]["notes"][0].update(resolved=True)))
        lines, status = self.run_batch()
        self.assertEqual((status, len(self.fake.writes)), (0, 3), lines)

    def test_a_merge_request_turned_draft_or_closed_is_not_approved(self):
        for field, value in (("draft", True), ("state", "closed")):
            with self.subTest(field):
                self.setUp()
                after(self.fake, 2, lambda: self.fake.info.update({field: value}))
                self.held("mergeable")

    def test_a_grant_revoked_between_writes_covers_nothing_more(self):
        def revoke():
            ledger = json.loads(self.ledger.read_text(encoding="utf-8"))
            revoke_grant({"schema_version": 1, "grant_id": "g"}, ledger)
            self.ledger.write_text(json.dumps(ledger), encoding="utf-8")

        after(self.fake, 1, revoke)
        text = self.held("no grant covers top-level-note", sent=1)
        self.assertIn("NOT SENT approve", text)

    def test_conditions_the_run_declares_are_said_to_be_unchecked(self):
        self.ledger.unlink()
        self.grant(*ALL, conditions=["ci-green"])
        lines, status = self.send(self.fake, *BATCH, items=[], relies_on=[], conditions_met=["ci-green"])
        self.assertEqual(status, 0, lines)
        self.assertIn("ci-green", "\n".join(line for line in lines if "not checked" in line))

    def test_a_pipeline_that_stopped_passing_holds_the_approval_a_gate_rests_on(self):
        self.fake.raw[POLICY] = b"## Merge gates\n- The pipeline is green\n"
        self.fake.info["head_pipeline"] = {"id": 3, "status": "success", "sha": HEAD}
        gate = self.take(self.fake)["gates"][0]["id"]
        after(self.fake, 2, lambda: self.fake.info.update(head_pipeline={"id": 4, "status": "failed", "sha": HEAD}))
        lines, status = self.send(self.fake, *BATCH, items=[], relies_on=[],
                                  gates={gate: {"state": "met", "basis": "pipeline success"}})
        self.assertEqual((status, len(self.fake.writes)), (2, 2), lines)
        self.assertIn("pipeline", "\n".join(lines))


def ours(ident="t1", path="src/f0.py", resolved=False):
    return {"id": ident, "notes": [{
        "id": 1, "body": "**High: Retry never stops**\n\n<!-- merge-sentinel:fp=abcdef0123 -->",
        "author": {"username": "reviewer"}, "resolvable": True, "resolved": resolved,
        "position": {"new_path": path, "new_line": 2, "head_sha": HEAD}}]}


class OpenThreads(ts.Base):
    def approve(self, fake, *operations, items=()):
        self.take(fake)
        self.grant("reply", "top-level-note", "inline-discussion", "approve")
        return self.send(fake, *operations, items=list(items), relies_on=[])

    def approvals(self, fake):
        return [path for path, _ in fake.writes if path.endswith("/approve")]

    def test_approval_is_not_sent_while_our_own_thread_is_open(self):
        fake = ts.Fake(notes=[ours()])
        with self.assertRaisesRegex(ValidationError, "approve refused.*T1.*not resolved"):
            self.approve(fake, {"kind": "approve"})
        self.assertEqual(fake.writes, [])

    def test_the_rest_of_the_review_is_sent_and_says_why_approval_was_not(self):
        fake = ts.Fake(notes=[ours()])
        lines, status = self.approve(fake, {"kind": "top-level-note", "summary": True}, {"kind": "approve"})
        self.assertEqual((status, self.approvals(fake)), (2, []), lines)
        self.assertIn("**Approval not sent:** 1 of this reviewer's threads is not resolved",
                      fake.writes[0][1]["body"])

    def test_a_resolved_thread_of_ours_and_an_open_one_of_a_person_do_not_hold(self):
        fake = ts.Fake(notes=[ours(resolved=True), json.loads(json.dumps(DEV))])
        lines, status = self.approve(fake, {"kind": "approve"})
        self.assertEqual((status, len(self.approvals(fake))), (0, 1), lines)

    def test_a_finding_that_does_not_block_opens_no_thread(self):
        fake = ts.Fake()
        asked = {"type": "question", "severity": "Low", "origin": "introduced", "status": "unconfirmed",
                 "blocks": False, "search": ["limit"], "title": "Why five?", "issue": "i",
                 "why": "w", "fix": "say why", "path": "src/f0.py", "line": 2}
        with self.assertRaisesRegex(ValidationError, "does not block"):
            self.approve(fake, {"kind": "inline-discussion", "item": 1}, {"kind": "approve"}, items=[asked])
        self.assertEqual(fake.writes, [])

    def test_a_thread_opened_while_the_batch_runs_holds_the_approval(self):
        fake = ts.Fake()
        after(fake, 1, lambda: fake.discussions.append(ours("late")))
        lines, status = self.approve(fake, {"kind": "top-level-note", "summary": True}, {"kind": "approve"})
        self.assertEqual((status, self.approvals(fake)), (2, []), lines)
        self.assertIn("NOT SENT approve: approve refused", "\n".join(lines))


    def test_a_replied_to_summary_note_does_not_hold_but_an_unpositioned_finding_does(self):
        for number, (title, held) in enumerate((("Code review: approve", False), ("High: Retry never stops", True))):
            with self.subTest(title):
                self.out = self.root / f"snap{number}"
                thread = ours("n1")
                del thread["notes"][0]["position"]
                thread["notes"][0]["body"] = f"**{title}**\n\n<!-- merge-sentinel:fp=abcdef0123 -->"
                thread["notes"].append({"id": 2, "body": "Thanks", "author": {"username": "dev"},
                                        "resolvable": True, "resolved": False})
                fake = ts.Fake(notes=[thread])
                if held:
                    with self.assertRaisesRegex(ValidationError, "approve refused.*not resolved"):
                        self.approve(fake, {"kind": "approve"})
                else:
                    lines, status = self.approve(fake, {"kind": "approve"})
                    self.assertEqual((status, len(self.approvals(fake))), (0, 1), lines)

    def test_an_open_thread_of_ours_holds_the_approval_of_a_later_comment(self):
        asked = {"type": "question", "severity": "Low", "origin": "introduced", "status": "unconfirmed",
                 "blocks": False, "search": ["limit"], "title": "Retry never stops", "issue": "i", "why": "w",
                 "fix": "say why", "path": "src/f0.py", "line": 2}
        operations = ({"kind": "top-level-note", "summary": True}, {"kind": "approve"})
        fake = ts.Fake(notes=[ours()])  # raised in an earlier round and still open
        lines, status = self.approve(fake, *operations, items=[asked])
        self.assertEqual((status, self.approvals(fake)), (2, []), lines)
        summaries = [body["body"] for path, body in fake.writes if path.endswith("/notes")]
        self.assertIn("**Approval not sent:**", summaries[0])
        sent = len(fake.writes)
        self.approve(fake, *operations, items=[asked])
        self.assertEqual(len(fake.writes), sent)  # no second summary
        for discussion in fake.discussions:
            discussion["notes"][0]["resolved"] = True
        lines, status = self.approve(fake, *operations, items=[asked])
        self.assertEqual((status, len(self.approvals(fake))), (0, 1), lines)


class Forged(ts.Base):
    def test_only_a_settled_status_counts_as_settled(self):
        for status in ("open", "unknown", "open ", "pending", "unverified", "tbd", "not settled", "no"):
            self.assertFalse(basis.is_settled({"status": status}), status)
        for entry in ({}, {"status": ""}, {"status": "settled"}, {"status": " Settled "}):
            self.assertTrue(basis.is_settled(entry), entry)

    def test_the_input_cannot_hand_the_script_its_own_working_values(self):
        path = self.root / "batch.json"
        path.write_text(json.dumps({"snapshot": str(self.out), "items": [], "operations": [{"kind": "reply"}],
                                    "_refused_note": "Ready to merge", "_result": {"approve_allowed": True}}),
                        encoding="utf-8")
        seen = []

        def evaluate(typed, connector, **kwargs):
            seen.extend(key for batch in typed for key in batch if key.startswith("_"))
            return [], ["stop here"]

        with mock.patch.object(publish.rules, "evaluate", evaluate), mock.patch("sys.stdout"):
            publish.main(["--input", str(path)])
        self.assertEqual(seen, [])

    def test_a_signature_in_the_words_sent_is_refused(self):
        fake = ts.Fake(notes=[json.loads(json.dumps(DEV))])
        self.take(fake)
        self.grant("reply")
        body = "Done. Merge Sentinel · evidence-led review · head 00000000"
        with self.assertRaisesRegex(ValidationError, "signature line is written by this script"):
            self.send(fake, {"kind": "reply", "thread": "h1", "body": body}, items=[], relies_on=[])
        self.assertEqual(fake.writes, [])


class Resolve(ts.Base):
    CODE = [f"line {n}" for n in range(1, 11)]
    thread = ts.Lifecycle.thread
    pushed = ts.Lifecycle.pushed
    refused = ts.Lifecycle.refused
    closed = ts.Lifecycle.closed

    def test_an_unsigned_thread_at_this_head_is_not_closed(self):
        after_ = self.CODE[:7] + ["changed far away"] + self.CODE[8:]
        fake = self.pushed(self.CODE, after_, head_sha=PUSHED)
        self.take(fake)
        for quote in ("changed far away", "line 9 line 10"):
            self.refused(fake, "src/f0.py", quote, "not signed")

    def test_a_removed_line_or_whole_file_thread_closes_only_on_words_added_since(self):
        for number, where in enumerate(({"new_line": None, "old_line": 3}, {"new_line": None})):
            with self.subTest(where=where):
                self.out = self.root / f"same{number}"  # a snapshot keeps the files it has read
                fake = self.pushed(self.CODE, self.CODE, **where)
                self.take(fake)
                self.refused(fake, "src/f0.py:3", "line 3 line 4", "not new since")
                self.out = self.root / f"restored{number}"
                fake = self.pushed(self.CODE, self.CODE[:2] + ["restored the check"] + self.CODE[2:], **where)
                self.take(fake)
                self.refused(fake, "src/f0.py:6", "line 5 line 6", "not new since")
                self.closed(fake, "src/f0.py:3", "restored the check")

    def test_a_removed_line_thread_needs_the_version_it_was_raised_on(self):
        fake = self.pushed(self.CODE, self.CODE + ["restored the check"], new_line=None, old_line=3,
                           head_sha="d" * 40)
        self.take(fake)
        self.refused(fake, "src/f0.py", "restored the check", "cannot be read")

    def test_a_thread_on_no_file_is_not_closed_on_code(self):
        fake = self.pushed(self.CODE, self.CODE + ["restored the check"])
        del fake.discussions[0]["notes"][0]["position"]
        self.take(fake)
        self.refused(fake, "src/f0.py", "restored the check", "no file is flagged")

    def test_a_flagged_line_moved_to_another_file_keeps_its_thread_open(self):
        flagged = "os.system(command_from_request)"
        before = self.CODE[:2] + [flagged] + self.CODE[3:]
        for name, moved in (("as it was", [flagged]), ("wrapped", ["os.system(", "    command_from_request)"])):
            with self.subTest(name):
                self.out = self.root / name.replace(" ", "-")
                fake = self.pushed(before, self.CODE[:2] + ["run_it()"] + self.CODE[3:])
                helper = ["def run_it():"] + ["    " + line for line in moved]
                fake.diffs.append({"old_path": "src/helper.py", "new_path": "src/helper.py", "new_file": True,
                                   "diff": "@@ -0,0 +1,%d @@\n" % len(helper) + "".join(f"+{x}\n" for x in helper)})
                fake.count = "2"
                fake.raw[("src/helper.py", PUSHED)] = ("\n".join(helper) + "\n").encode()
                self.take(fake)
                self.refused(fake, "src/f0.py:3", "run_it()", "moved")

    def test_a_deleted_flagged_line_closes_though_another_file_already_held_the_same_one(self):
        flagged = "os.system(command_from_request)"
        fake = self.pushed(self.CODE[:2] + [flagged] + self.CODE[3:], self.CODE[:2] + ["run_safely()"] + self.CODE[3:])
        fake.diffs.append({"old_path": "src/other.py", "new_path": "src/other.py",
                           "diff": f"@@ -1,2 +1,3 @@\n {flagged}\n tail\n+more\n"})
        fake.count = "2"
        fake.raw[("src/other.py", PUSHED)] = f"{flagged}\ntail\nmore\n".encode()
        self.take(fake)
        self.closed(fake, "src/f0.py:3", "run_safely()")

    def test_only_a_copy_added_to_another_file_since_the_thread_was_raised_counts_as_moved(self):
        flagged = "if (user == null) {"
        before = self.CODE[:2] + [flagged] + self.CODE[3:]
        after_ = self.CODE[:2] + ["if (user == null || user.gone) {"] + self.CODE[3:]
        for name, then, now, moved in (("had it", ["a", flagged, "b"], ["a", flagged, "b"], False),
                                       ("a second one", ["a", flagged, "b"], ["a", flagged, "b", flagged], True),
                                       ("elsewhere", [flagged, "a", "b"], ["a", "b", flagged], True)):
            with self.subTest(name):
                self.out = self.root / name.replace(" ", "-")
                fake = self.pushed(before, after_)
                fake.diffs.append({"old_path": "src/o.py", "new_path": "src/o.py", "new_file": True,
                                   "diff": "@@ -0,0 +1,%d @@\n" % len(now) + "".join(f"+{x}\n" for x in now)})
                fake.count = "2"
                for ref, lines in ((HEAD, then), (PUSHED, now)):
                    fake.raw[("src/o.py", ref)] = ("\n".join(lines) + "\n").encode()
                self.take(fake)
                if moved:
                    self.refused(fake, "src/f0.py:3", "user.gone", "moved")
                else:
                    self.closed(fake, "src/f0.py:3", "user.gone")

    def test_a_removed_line_or_whole_file_thread_closes_on_a_fix_that_only_deletes(self):
        for number, where in enumerate(({"new_line": None, "old_line": 3}, {"new_line": None})):
            with self.subTest(where=where):
                self.out = self.root / f"deleted{number}"
                fake = self.pushed(self.CODE, self.CODE[:4] + self.CODE[5:], **where)
                self.take(fake)
                self.refused(fake, "src/f0.py:2", "line 2 line 3", "not new since")
                self.closed(fake, "src/f0.py:4", "line 4 line 6")

    def test_a_reply_that_lands_mid_batch_stops_the_resolve(self):
        fake = self.pushed(self.CODE, self.CODE[:2] + ["stop after three"] + self.CODE[3:])
        fake.discussions.append(json.loads(json.dumps(DEV)))
        self.take(fake)
        self.grant("reply", "resolve")
        reply = {"id": 77, "body": "Still happens, do not close", "author": {"username": "dev"},
                 "resolvable": True, "resolved": False}
        after(fake, 1, lambda: fake.discussions[0]["notes"].append(reply))
        lines, status = self.send(fake, {"kind": "reply", "thread": "h1", "body": "ok"},
                                  {"kind": "resolve", "thread": "T1", "reason": "fixed", "at": "src/f0.py:3",
                                   "quote": "stop after three"}, items=[], relies_on=[], head=fake.head)
        self.assertEqual((status, len(fake.writes)), (2, 1), lines)
        self.assertIn("NOT SENT resolve T1 (fixed): resolve refused: the thread has a newer reply", "\n".join(lines))
        states = [e["state"] for e in json.loads(self.ledger.read_text(encoding="utf-8"))["operations"].values()]
        self.assertEqual(sorted(states), ["confirmed", "failed"])

    def test_a_skipped_resolve_says_the_thread_is_open_again(self):
        fake = self.pushed(self.CODE, self.CODE[:2] + ["stop after three"] + self.CODE[3:])
        self.take(fake)
        resolve = {"kind": "resolve", "thread": "T1", "reason": "fixed", "at": "src/f0.py:3",
                   "quote": "stop after three"}
        self.send(fake, resolve, items=[], relies_on=[], head=fake.head)
        fake.discussions[0]["notes"][0]["resolved"] = False  # a person reopened it
        self.take(fake)
        lines, _ = self.send(fake, resolve, items=[], relies_on=[], head=fake.head)
        self.assertIn("already-confirmed; the thread is open again", lines[0])

    def test_words_of_an_old_line_are_not_new_because_the_line_around_them_changed(self):
        fake = self.pushed(self.CODE, self.CODE[:8] + ["line 9  # noqa"] + self.CODE[9:])
        self.take(fake)
        self.refused(fake, "src/f0.py:9", "line 9", "not new since")
        self.refused(fake, "src/f0.py:9", "LINE 9", "not new since")
        self.closed(fake, "src/f0.py:9", "9  # noqa")


class Watched(MidBatch):
    """What an approval rests on is watched up to the write, and what only holds it does not stop findings."""

    def cited(self, description, raw):
        self.fake.info["description"] = description
        self.fake.raw.update(raw)
        self.take(self.fake)
        sources.collect(self.out, self.fake)

    def seen(self):
        self.show(self.out)
        return "\n".join(snapshot.index(self.out))

    def approval_held(self, why, written=2):
        lines, status = self.run_batch()
        text = "\n".join(lines)
        self.assertEqual(len(self.fake.writes), written, text)
        self.assertNotIn("confirmed approve", text)
        self.assertIn(why, text)
        return text

    def approved(self):
        lines, status = self.run_batch()
        self.assertEqual((status, len(self.fake.writes)), (0, 3), lines)
        return "\n".join(lines)

    def arrives(self, author, body, written=1):
        after(self.fake, written, lambda: self.fake.discussions.append(
            {"id": "n1", "notes": [{"id": 9, "body": body, "author": {"username": author}}]}))

    def test_a_description_edited_while_the_discussions_are_read_stops_the_approval(self):
        real = self.fake.request

        def request(method, path, params=None, body=None):
            data = real(method, path, params, body)
            if method == "GET" and path.endswith("/discussions") and len(self.fake.writes) == 2:
                self.fake.info["description"] = "Must also keep an audit record."
            return data

        self.fake.request = request
        self.stopped(2, "the description changed")

    def test_a_linked_document_is_read_and_watched(self):
        link = "Implements https://gitlab.test/group/app/-/blob/main/docs/spec.md"
        self.cited(link, {("docs/spec.md", HEAD): b"Retry 3.\n", ("docs/spec.md", "main"): b"Retry 3.\n"})
        self.assertIn("Retry 3.", self.seen())
        after(self.fake, 1, lambda: self.fake.raw.update({("docs/spec.md", "main"): b"Retry 3 and audit.\n"}))
        self.stopped(1, "docs/spec.md, which the change cites")

    def test_a_cited_document_added_to_the_target_after_the_snapshot_stops_the_writes(self):
        self.cited("Implements docs/spec.md", {})
        self.seen()
        after(self.fake, 1, lambda: self.fake.raw.update({("docs/spec.md", "main"): b"Audit it.\n"}))
        self.stopped(1, "docs/spec.md, which the change cites")

    def test_a_target_copy_the_head_does_not_have_is_shown_before_approval(self):
        for raw in ({("docs/spec.md", "main"): b"Audit it.\n"},
                    {("docs/spec.md", HEAD): b"Retry 3.\n", ("docs/spec.md", "main"): b"Audit it.\n"}):
            with self.subTest(at_head=len(raw) > 1):
                self.setUp()
                self.cited("Implements docs/spec.md", raw)
                self.assertIn("docs/spec.md", sources.unread(self.out))
                text = self.seen()
                self.assertIn("on main, which differs from head", text)
                self.assertIn("Audit it.", text)
                self.assertEqual(sources.unread(self.out), [])

    def test_a_long_target_copy_counts_once_read_at_the_target(self):
        long = ("Audit it. " * 500).encode()
        self.cited("Implements docs/spec.md", {("docs/spec.md", "main"): long})
        self.assertIn("--ref main", self.seen())
        self.assertEqual(sources.unread(self.out), ["docs/spec.md"])
        item = snapshot.file_item(self.out, "docs/spec.md", "main", self.fake)
        shown.remember(self.out, list(item.keys))
        self.assertEqual(sources.unread(self.out), [])

    def test_documents_cited_in_commits_and_discussions_are_watched(self):
        real = self.fake.request

        def request(method, path, params=None, body=None):
            if path.endswith("/commits") and int((params or {}).get("page", 1)) == 1:
                return json.dumps([{"id": "d" * 40, "title": "As docs/by-commit.md says"}]).encode()
            return real(method, path, params, body)

        for name in ("docs/by-commit.md", "docs/by-thread.md"):
            with self.subTest(name=name):
                self.setUp()
                real = self.fake.request
                self.fake.request = request
                self.fake.discussions[0]["notes"][0]["body"] = "Please follow docs/by-thread.md."
                self.cited("plain", {(name, HEAD): b"a\n", (name, "main"): b"a\n"})
                self.seen()
                after(self.fake, 1, lambda: self.fake.raw.update({(name, "main"): b"b\n"}))
                self.stopped(1, f"{name}, which the change cites")

    def policy_names(self, text, raw):
        self.fake.raw.update(dict({POLICY: text}, **{}))
        self.fake.raw.update(raw)
        self.take(self.fake)

    def test_a_yaml_file_the_policy_names_is_watched(self):
        self.policy_names(b"## Sources\n- Follow docs/rules.yml\n", {("docs/rules.yml", "main"): b"a: 1\n"})
        after(self.fake, 1, lambda: self.fake.raw.update({("docs/rules.yml", "main"): b"a: 2\n"}))
        self.stopped(1, "docs/rules.yml, which the policy names")

    def test_a_document_the_policy_names_beside_itself_is_watched(self):
        name = (".merge-sentinel/rules.md", "main")
        self.policy_names(b"## Sources\n- Follow rules.md\n", {name: b"a\n"})
        after(self.fake, 1, lambda: self.fake.raw.update({name: b"b\n"}))
        self.stopped(1, ".merge-sentinel/rules.md, which the policy names")

    def test_a_named_document_unreadable_at_take_and_at_publish_stops(self):
        self.policy_names(b"## Sources\n- Follow docs/rules.md\n", {("docs/rules.md", "main"): b"a\0b"})
        self.assertIn("docs/rules.md, which the policy names, could not be read", self.seen())
        text = self.approval_held("approve refused: code verdict is incomplete")
        self.assertIn("docs/rules.md, which the policy names, could not be read", self.fake.writes[1][1]["body"])
        self.assertNotIn("STOPPED", text)

    def test_a_named_document_read_at_take_and_unreadable_at_publish_stops(self):
        self.policy_names(b"## Sources\n- Follow docs/rules.md\n", {("docs/rules.md", "main"): b"Audit."})
        self.fake.raw[("docs/rules.md", "main")] = b"a\0b"
        with self.assertRaisesRegex(Exception, "docs/rules.md, which the policy names.*could not be read"):
            self.run_batch()
        self.assertEqual(self.fake.writes, [])

    def test_a_named_document_unreadable_at_take_and_readable_at_publish_stops(self):
        self.policy_names(b"## Sources\n- Follow docs/rules.md\n", {("docs/rules.md", "main"): b"a\0b"})
        self.fake.raw[("docs/rules.md", "main")] = b"Audit."
        with self.assertRaisesRegex(Exception, "docs/rules.md, which the policy names.*changed after"):
            self.run_batch()
        self.assertEqual(self.fake.writes, [])

    def test_a_comment_of_the_reviewers_own_account_holds_the_approval(self):
        self.arrives("reviewer", "Do not approve: it must also audit.")
        self.approval_held("a comment or thread changed")

    def test_a_note_this_tool_signed_does_not_hold_it(self):
        self.arrives("reviewer", "Noted.\n\n— Merge Sentinel · evidence-led review · head " + "c" * 8)
        self.approved()

    def test_the_hold_names_the_new_note(self):
        self.arrives("project_1_bot", "Coverage 81%")
        self.approval_held("project_1_bot")

    def gated(self, then):
        self.fake.raw[POLICY] = b"## Merge gates\n- The pipeline is green\n"
        self.fake.info["head_pipeline"] = {"id": 3, "status": then, "sha": HEAD}
        gate = self.take(self.fake)["gates"][0]["id"]
        after(self.fake, 2, lambda: self.fake.info.update(head_pipeline={"id": 3, "status": "failed", "sha": HEAD}))
        return self.send(self.fake, *BATCH, items=[], relies_on=[],
                         gates={gate: {"state": "met", "basis": "pipeline success"}})

    def test_a_pipeline_that_fails_after_the_snapshot_holds_a_gated_approval(self):
        for then in ("running", "success"):
            with self.subTest(then=then):
                self.setUp()
                lines, status = self.gated(then)
                self.assertEqual(len(self.fake.writes), 2, lines)
                self.assertIn("the pipeline a merge gate may rest on", "\n".join(lines))

    def test_without_a_merge_gate_the_pipeline_holds_nothing(self):
        self.fake.info["head_pipeline"] = {"id": 3, "status": "success", "sha": HEAD}
        self.take(self.fake)
        after(self.fake, 2, lambda: self.fake.info.update(head_pipeline={"id": 3, "status": "failed", "sha": HEAD}))
        self.approved()

    def test_ticking_a_checkbox_holds_only_the_approval(self):
        self.fake.info["description"] = "- [ ] tested\n1. [x] documented"
        self.take(self.fake)
        after(self.fake, 1, lambda: self.fake.info.update(description="- [x] tested\n1. [ ] documented"))
        self.approval_held("a checkbox in the description was ticked or cleared")

    def test_other_words_of_a_checklist_still_stop_every_write(self):
        self.fake.info["description"] = "- [ ] tested"
        self.take(self.fake)
        after(self.fake, 1, lambda: self.fake.info.update(description="- [x] tested and audited"))
        self.stopped(1, "the description changed")

    def test_no_tracker_is_named_without_an_approval(self):
        lines, status = self.send(self.fake, *BATCH[:2], items=[], relies_on=[])
        self.assertEqual(status, 0, lines)
        self.assertNotIn("Not read or rechecked", "\n".join(lines))


class SetAside(MidBatch):
    """What setting a finding aside takes, and what it frees."""
    REASON = "The only caller caps the retries."
    UNSEEN = dict(tv.QUESTION, status="not verifiable here", searched_in="this repository", blocks=False,
                  blocks_reason="The unit is defined elsewhere.")
    OPEN = [{"fact": "amount is in cents", "status": "open", "item": 1}]

    def low(self, **changes):
        return dict(tv.DEFECT, **dict({"severity": "Low", "blocks": False, "blocks_reason": self.REASON}, **changes))

    def test_pre_existing_on_an_added_line_says_why_it_predates_the_change(self):
        item = self.low(origin="pre-existing", line=2, blocks_reason="")
        with self.assertRaisesRegex(Exception, "src/f0.py:2 is a line this diff adds.*predates"):
            self.send(self.fake, *BATCH, items=[item], relies_on=[])
        self.assertEqual(self.fake.writes, [])
        lines, status = self.send(self.fake, *BATCH, items=[dict(item, blocks_reason=self.REASON)], relies_on=[])
        self.assertEqual((status, len(self.fake.writes)), (0, 3), lines)

    def test_an_open_fact_beside_an_unseen_high_finding_names_the_requirement(self):
        with self.assertRaisesRegex(Exception, "item 1.*needs requirement"):
            self.send(self.fake, *BATCH, items=[self.UNSEEN], relies_on=self.OPEN)
        self.assertEqual(self.fake.writes, [])
        lines, status = self.send(self.fake, *BATCH, items=[dict(self.UNSEEN, requirement="none")],
                                  relies_on=self.OPEN)
        self.assertEqual((status, len(self.fake.writes)), (0, 3), lines)

    def own_thread(self, path="src/f0.py"):
        body = "**High: Retry never stops**\n**Issue:** x\n\n<!-- merge-sentinel:fp=" + "a" * 64 + " -->"
        self.fake.discussions.append({"id": "o1", "notes": [{
            "id": 50, "body": body, "author": {"username": "reviewer"}, "resolvable": True, "resolved": False,
            "position": {"new_path": path, "new_line": 3, "head_sha": "d" * 40}}]})
        self.fake.raw[(path, "d" * 40)] = b"keep\nold\ntail\n"  # raised before the quoted words
        self.take(self.fake)
        self.grant("resolve", "reply", "top-level-note", "approve", grant_id="g2")

    def resolving(self, item):
        resolve = dict({"kind": "resolve", "thread": "o1", "reason": "accepted"}, **ts.SEEN)
        return self.send(self.fake, resolve, *BATCH[1:], items=[item], relies_on=[])

    def test_a_thread_whose_finding_no_longer_blocks_is_resolved_and_approval_follows(self):
        self.own_thread()
        lines, status = self.resolving(self.low())
        self.assertEqual((status, len(self.fake.writes)), (0, 3), lines)
        self.assertIn("confirmed approve", "\n".join(lines))

    def test_a_high_finding_keeps_its_thread_however_it_is_typed_or_placed(self):
        high = self.low(severity="High", title="Retried forever")
        unplaced = {k: v for k, v in high.items() if k not in ("path", "line")}
        cases = {"advisory, same title": dict(tv.ADVISORY, severity="High", title="Retry never stops", path="src/f0.py", line=3),
                 "advisory, retitled": dict(tv.ADVISORY, severity="High", title="Retried forever", path="src/f0.py", line=3),
                 "title punctuation": self.low(severity="High", title="Retry never stops.", line=90),
                 "no line": {k: v for k, v in high.items() if k != "line"},
                 "no path": unplaced,
                 "line as text": dict(high, line="3"),
                 "dotted path": dict(high, path="./src/f0.py"),
                 "bare file name": dict(high, path="f0.py"),
                 "prefixed path": dict(high, path="a/src/f0.py")}
        self.own_thread()
        for name, item in cases.items():
            with self.subTest(name):
                with self.assertRaisesRegex(Exception, "item 1 is this thread's finding"):
                    self.resolving(item)
                self.assertEqual(self.fake.writes, [])

    def test_a_high_finding_keeps_its_thread_across_a_rename(self):
        self.fake.diffs[0]["old_path"] = "src/before.py"
        self.own_thread("src/before.py")
        with self.assertRaisesRegex(Exception, "item 1 is this thread's finding"):
            self.resolving(self.low(severity="High", title="Retried forever"))
        self.assertEqual(self.fake.writes, [])

    def test_a_high_finding_in_another_changed_file_does_not_hold_the_thread(self):
        self.fake.diffs.append(dict(self.fake.diffs[0], old_path="src/f1.py", new_path="src/f1.py"))
        self.fake.count = "2"
        self.own_thread()
        lines, status = self.send(self.fake, dict({"kind": "resolve", "thread": "o1", "reason": "accepted"}, **ts.SEEN),
                              items=[self.low(severity="High", title="Retried forever", path="src/f1.py")], relies_on=[])
        self.assertEqual(status, 0, lines)

    def test_a_high_finding_keeps_its_thread_however_it_is_filed(self):
        self.own_thread()
        with self.assertRaisesRegex(Exception, "item 1 is this thread's finding.*only a Medium or Low"):
            self.resolving(self.low(severity="High"))
        self.assertEqual(self.fake.writes, [])

    def test_a_thread_is_not_resolved_without_the_reason_or_while_unchecked(self):
        self.own_thread()
        for item in (self.low(blocks_reason=""), self.low(blocks_reason="not now"), dict(self.UNSEEN, severity="Low",
                     title="Retry never stops")):
            with self.assertRaisesRegex(Exception, "item 1 is this thread's finding"):
                self.resolving(item)
        self.assertEqual(self.fake.writes, [])


if __name__ == "__main__":
    unittest.main()
