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
from reviewlib import basis, gitlab  # noqa: E402
from validate_publication import ValidationError  # noqa: E402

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

    def test_a_thread_this_batch_opens_holds_its_approval(self):
        fake = ts.Fake()
        asked = {"type": "question", "decides": False, "not_blocking_because": "either value works", "search": ["limit"],
                 "title": "Why five?", "issue": "i",
                 "why": "w", "fix": "say why", "path": "src/f0.py", "line": 2}
        lines, status = self.approve(fake, {"kind": "inline-discussion", "item": 1}, {"kind": "approve"},
                                     items=[asked])
        self.assertEqual((status, self.approvals(fake)), (2, []), lines)

    def test_a_thread_opened_while_the_batch_runs_holds_the_approval(self):
        fake = ts.Fake()
        after(fake, 1, lambda: fake.discussions.append(ours("late")))
        lines, status = self.approve(fake, {"kind": "top-level-note", "summary": True}, {"kind": "approve"})
        self.assertEqual((status, self.approvals(fake)), (2, []), lines)
        self.assertIn("NOT SENT approve: approve refused", "\n".join(lines))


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

    def test_words_of_an_old_line_are_not_new_because_the_line_around_them_changed(self):
        fake = self.pushed(self.CODE, self.CODE[:8] + ["line 9  # noqa"] + self.CODE[9:])
        self.take(fake)
        self.refused(fake, "src/f0.py:9", "line 9", "not new since")
        self.refused(fake, "src/f0.py:9", "LINE 9", "not new since")
        self.closed(fake, "src/f0.py:9", "9  # noqa")


if __name__ == "__main__":
    unittest.main()
