"""Snapshot and publisher behaviour against an in-memory GitLab."""
from __future__ import annotations

import difflib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import publish  # noqa: E402
import snapshot as cli  # noqa: E402
import validate_publication as guard  # noqa: E402
from reviewlib import basis, gitlab, shown, snapshot, sources, usages  # noqa: E402
from reviewlib.models import LockedError, ValidationError  # noqa: E402

HEAD, BASE = "h" * 40, "b" * 40
DIFF = "@@ -1,3 +1,4 @@\n keep\n-old\n+new\n+added\n tail\n"


class Fake(gitlab.Transport):
    host = "gitlab.test"

    def __init__(self, files=1, notes=()):
        self.head, self.writes, self.fail = HEAD, [], None
        self.diffs = [{"old_path": f"src/f{n}.py", "new_path": f"src/f{n}.py", "diff": DIFF} for n in range(files)]
        self.discussions = list(notes)
        self.raw = {}
        self.info = {}  # fields of the merge request a test sets or changes
        self.count = str(files)

    def request(self, method, path, params=None, body=None):
        if method != "GET":
            if self.fail:
                error, self.fail = self.fail, None
                if error.sent:
                    self._apply(path, body)
                raise error
            return json.dumps(self._apply(path, body)).encode()
        page = int((params or {}).get("page", 1))
        if path.endswith("/raw"):
            name = urllib.parse.unquote(path.split("/files/")[1][:-4])
            key = (name, params["ref"])
            if key not in self.raw:
                raise gitlab.TransportError("missing", 404)
            return self.raw[key]
        for suffix, items in (("/diffs", self.diffs), ("/discussions", self.discussions), ("/commits", []),
                              ("/jobs", [])):
            if path.endswith(suffix):
                return json.dumps(items[(page - 1) * 100:page * 100]).encode()
        if path == "user":
            return b'{"username": "reviewer"}'
        if path.endswith("/approvals"):
            return b'{"approvals_left": 1}'
        return json.dumps(dict({
            "diff_refs": {"base_sha": BASE, "start_sha": BASE, "head_sha": self.head},
            "changes_count": self.count, "title": "T ABC-12", "description": "see group/lib!7",
            "target_branch": "main", "detailed_merge_status": "mergeable"}, **self.info)).encode()

    def _apply(self, path, body):
        self.writes.append((path, body))
        if "?resolved=" in path:
            for discussion in self.discussions:
                if path.split("/discussions/")[1].startswith(discussion["id"] + "?"):
                    for entry in discussion["notes"]:
                        entry["resolved"] = path.endswith("true")
            return {}
        number = len(self.writes)
        note = {"id": 900 + number, "body": (body or {}).get("body", ""), "position": (body or {}).get("position"),
                "author": {"username": "reviewer"}, "resolvable": path.endswith("/discussions"), "resolved": False}
        self.discussions.append({"id": f"d{number}", "notes": [note]})
        return {"id": f"d{number}" if path.endswith("/discussions") else note["id"]}


SEEN = {"at": "src/f0.py", "quote": "new added"}  # words of DIFF's new side
MOVED = {"at": "src/f0.py", "quote": "line 9"}  # present in every version Lifecycle.pushed makes


def note(ident, body, resolved=True, path="src/f0.py"):
    return {"id": ident, "notes": [{"id": 1, "body": body, "author": {"username": "dev"}, "resolvable": True,
                                    "resolved": resolved, "position": {"new_path": path, "new_line": 2}}]}


class Base(unittest.TestCase):
    def setUp(self):
        approval = mock.patch.dict(os.environ, {"MERGE_SENTINEL_APPROVAL": "allow"})  # any host may approve in tests
        approval.start()
        self.addCleanup(approval.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out, self.ledger = self.root / "snap", self.root / "ledger.json"

    def take(self, fake):
        snapshot.fetch(fake, "group/app!5", self.out)
        return self.finished(self.out)

    def finished(self, out):
        """The rest of what the take command does after a fetch, without looking for sources."""
        sources.save(out, [], [])
        snapshot.finish(out)
        self.show(out)
        return snapshot.load(out)

    def show(self, out):
        """Everything the command prints without being asked for more, and the texts it points at."""
        items = snapshot.index(out, True) + snapshot.show_items(out, False) + snapshot.show_items(out, True)
        for number in range(1, len(snapshot.paginate(items, snapshot.BUDGET)) + 1):
            shown.record([out], items, snapshot.BUDGET, number)

    def grant(self, *operations, **extra):
        ledger = guard._load_ledger(self.ledger)
        guard.add_grant(dict({"schema_version": 1, "grant_id": "g", "repository": "group/app",
                              "merge_requests": ["5"], "operations": list(operations), "source": "user"}, **extra),
                        ledger)
        self.ledger.write_text(json.dumps(ledger), encoding="utf-8")

    def send(self, fake, *operations, **extra):
        return publish.publish(fake, self.out, self.ledger, dict({"operations": list(operations), "head": HEAD}, **extra))


class Snapshot(Base):
    def test_every_page_of_a_large_change_is_fetched(self):
        state = self.take(Fake(files=230))
        self.assertEqual((len(state["files"]), state["complete"]), (230, True))

    def test_server_that_fails_on_large_pages_is_still_read_completely(self):
        fake = Fake(files=45)
        real = fake.request

        def flaky(method, path, params=None, body=None):
            if path.endswith("/diffs"):
                page, size = params["page"], params["per_page"]
                if size > 20:
                    raise gitlab.TransportError("boom", 500)
                return json.dumps(fake.diffs[(page - 1) * size:page * size]).encode()
            return real(method, path, params, body)

        fake.request = flaky
        self.assertEqual(len(self.take(fake)["files"]), 45)

    def test_count_mismatch_is_incomplete(self):
        fake = Fake(files=2)
        fake.count = "3"
        state = self.take(fake)
        self.assertFalse(state["complete"])
        self.assertIn("INCOMPLETE", "\n".join(snapshot.index(self.out)))

    def test_collapsed_diff_is_computed_from_both_revisions(self):
        fake = Fake()
        fake.diffs[0].update(diff="", collapsed=True)
        fake.raw = {("src/f0.py", BASE): b"a\nb\n", ("src/f0.py", HEAD): b"a\nc\n"}
        state = self.take(fake)
        self.assertEqual(state["files"][0]["source"], "computed")
        self.assertIn("+c", snapshot.diff_text(self.out, state["files"][0]))

    def test_unreadable_diff_is_reported(self):
        fake = Fake()
        fake.diffs[0].update(diff="", too_large=True)
        fake.raw = {("src/f0.py", BASE): b"\0", ("src/f0.py", HEAD): b"\0"}
        self.assertFalse(self.take(fake)["complete"])

    def test_paging_loses_nothing(self):
        items = ["x" * 50, "y\n" * 400, "z" * 2500, "tail"]
        pages = snapshot.paginate(items, 1000)
        self.assertTrue(all(len(p) <= 1200 for p in pages))
        joined = "".join(pages).replace("\n", "")
        self.assertEqual((joined.count("z"), joined.count("y") >= 400), (2500, True))

    def test_long_output_warns_against_cutting_it(self):
        self.assertIn("do not cut", snapshot.page(["line\n" * 100], 1, 28000, "x").split("\n")[0])

    def test_index_points_at_long_threads_and_grep_reaches_them(self):
        deep = "x\n" * 9000 + "the retry limit must stay at 3"
        self.take(Fake(notes=[note("abc", deep)]))
        text = "\n".join(snapshot.index(self.out))
        self.assertIn("preview", text)
        self.assertIn("threads <dir>", text)
        self.assertIn("retry limit", "\n".join(snapshot.index(self.out, full=True)))
        self.assertIn("retry limit", "\n".join(snapshot.grep(self.out, "retry limit")))
        self.assertIn("retry limit", "\n".join(snapshot.thread_items(self.out, ["T1"])))

    def test_names_from_the_change_are_not_used_as_paths(self):
        fake = Fake(notes=[note("../../escape", "hi")])
        fake.diffs[0]["new_path"] = "../../outside.py"
        self.take(fake)
        self.assertFalse((self.root / "outside.py").exists())
        self.assertFalse(any(p.name == "escape" for p in self.root.rglob("*")))

    def test_second_take_reports_what_moved(self):
        fake = Fake(files=2)
        self.take(fake)
        fake.diffs[1]["diff"] = DIFF.replace("+added", "+other")
        previous = snapshot.fetch(fake, "group/app!5", self.out)
        text = "\n".join(snapshot.delta(previous, snapshot.load(self.out)))
        self.assertIn("changed diff: src/f1.py", text)
        self.assertIn("diffs unchanged: 1", text)


class Host(unittest.TestCase):
    ENV = {"MERGE_SENTINEL_GITLAB_HOST": "https://gitlab.example.com", "GITLAB_TOKEN": "t"}

    def test_only_a_configured_host_gets_the_token(self):
        self.assertEqual(gitlab.resolve_host(None, self.ENV, cwd="/nonexistent"), "gitlab.example.com")
        with self.assertRaises(gitlab.TransportError):
            gitlab.resolve_host("evil.example.net", self.ENV, cwd="/nonexistent")

    def test_plain_http_only_when_the_users_setup_says_so(self):
        plain = dict(self.ENV, MERGE_SENTINEL_GITLAB_HOST="http://gitlab.internal")
        self.assertTrue(gitlab.connect(None, None, env=plain).base.startswith("http://"))
        secure = gitlab.connect("http://gitlab.example.com", None, env=self.ENV)
        self.assertTrue(secure.base.startswith("https://"))

    def test_only_gitlab_token_variables_and_no_redirects(self):
        with self.assertRaises(gitlab.TransportError):
            gitlab.connect(None, "OTHER_SECRET", env=dict(self.ENV, OTHER_SECRET="s"))
        self.assertIsNone(gitlab._NoRedirect().redirect_request(None, None, 302, "", {}, "https://x"))
        self.assertTrue(gitlab.connect(None, None, env=self.ENV).base.startswith("https://"))


class Publish(Base):
    INLINE = {"kind": "inline-discussion", "path": "src/f0.py", "line": 3, "severity": "High",
              "title": "broken", "issue": "i", "why": "w", "fix": "f"}

    def setUp(self):
        super().setUp()
        self.fake = Fake()
        self.take(self.fake)

    def test_needs_a_grant(self):
        with self.assertRaises(ValidationError):
            self.send(self.fake, self.INLINE)
        self.assertEqual(self.fake.writes, [])

    def test_batch_posts_with_computed_positions_and_is_not_repeated(self):
        self.grant("inline-discussion", "top-level-note")
        lines, status = self.send(self.fake, self.INLINE, {"kind": "top-level-note", "body": "summary"})
        self.assertEqual((status, len(self.fake.writes)), (0, 2))
        position = self.fake.writes[0][1]["position"]
        self.assertEqual((position["new_line"], position.get("old_line")), (3, None))
        lines, _ = self.send(self.fake, self.INLINE)
        self.assertEqual(len(self.fake.writes), 2)
        self.assertIn("skipped", lines[0])

    def test_line_outside_the_diff_stops_the_whole_batch(self):
        self.grant("inline-discussion", "top-level-note")
        with self.assertRaisesRegex(ValidationError, "new lines: 1-4"):
            self.send(self.fake, {"kind": "top-level-note", "body": "s"}, dict(self.INLINE, line=40))
        self.assertEqual(self.fake.writes, [])

    def test_moved_head_stops_every_write(self):
        self.grant("top-level-note")
        self.fake.head = "n" * 40
        with self.assertRaisesRegex(ValidationError, "stale head"):
            self.send(self.fake, {"kind": "top-level-note", "body": "s"})
        self.assertEqual(self.fake.writes, [])

    def test_lost_response_is_settled_from_the_remote_not_resent(self):
        self.grant("top-level-note", "inline-discussion")
        self.fake.fail = gitlab.TransportError("timeout", 0, sent=True)
        lines, status = self.send(self.fake, self.INLINE, {"kind": "top-level-note", "body": "s"})
        self.assertEqual(status, 5)
        self.assertIn("NOT SENT", "\n".join(lines))
        lines, status = self.send(self.fake, self.INLINE, {"kind": "top-level-note", "body": "s"})
        self.assertEqual((status, len(self.fake.writes)), (0, 2))

    def test_rejected_write_does_not_stop_the_others(self):
        self.grant("top-level-note", "inline-discussion")
        self.fake.fail = gitlab.TransportError("bad position", 400)
        lines, status = self.send(self.fake, self.INLINE, {"kind": "top-level-note", "body": "s"})
        self.assertEqual((status, len(self.fake.writes)), (5, 1))

    def test_a_finding_in_a_resolved_thread_is_skipped_loudly(self):
        self.grant("inline-discussion")
        self.send(self.fake, self.INLINE)
        self.fake.discussions[-1]["notes"][0]["resolved"] = True
        lines, _ = self.send(self.fake, self.INLINE)
        self.assertIn("reopen it and reply", lines[0])

    def test_grant_given_with_the_round_is_recorded_and_stays_revoked(self):
        item = {"kind": "top-level-note", "body": "s"}
        grant = {"operations": ["top-level-note"], "source": "user said post"}
        self.send(self.fake, item, grant=grant)
        self.assertEqual(len(self.fake.writes), 1)
        ledger = json.loads(self.ledger.read_text(encoding="utf-8"))
        for record in ledger["grants"].values():
            record["revoked"] = True
        self.ledger.write_text(json.dumps(ledger), encoding="utf-8")
        with self.assertRaises(ValidationError):
            self.send(self.fake, {"kind": "top-level-note", "body": "other"}, grant=grant)
        self.assertEqual(len(self.fake.writes), 1)

    def test_a_revoked_grant_does_not_return_under_other_words(self):
        grant = {"operations": ["top-level-note", "reply"], "source": "user said post"}
        self.send(self.fake, {"kind": "top-level-note", "body": "s"}, grant=grant)
        ledger = json.loads(self.ledger.read_text(encoding="utf-8"))
        for record in ledger["grants"].values():
            record["revoked"] = True
        self.ledger.write_text(json.dumps(ledger), encoding="utf-8")
        for changed in ({"source": "user said go ahead"},
                        {"source": "other words", "operations": ["reply", "top-level-note"]}):
            with self.assertRaisesRegex(ValidationError, "no grant covers.*same scope was revoked.*"
                                        "validate_publication.py grant --input", msg=changed):
                self.send(self.fake, {"kind": "top-level-note", "body": "other"}, grant=dict(grant, **changed))
        self.assertEqual(len(self.fake.writes), 1)
        self.send(self.fake, {"kind": "top-level-note", "body": "other"},  # less was allowed again
                  grant={"operations": ["top-level-note"], "source": "user said the note only"})
        self.assertEqual(len(self.fake.writes), 2)

    def test_revocation_is_named_only_where_it_is_why_the_write_is_refused(self):
        grant = {"operations": ["reply"], "source": "user said reply"}
        self.grant("reply")
        ledger = json.loads(self.ledger.read_text(encoding="utf-8"))
        ledger["grants"]["g"]["revoked"] = True
        self.ledger.write_text(json.dumps(ledger), encoding="utf-8")
        note = {"kind": "top-level-note", "body": "s"}
        with self.assertRaisesRegex(ValidationError, "no grant covers top-level-note") as caught:
            self.send(self.fake, note, grant=grant)
        self.assertNotIn("revoked", str(caught.exception))
        guard.add_grant({"schema_version": 1, "grant_id": "again", "repository": "group/app", "merge_requests": ["5"],
                         "operations": ["top-level-note"], "source": "user, again"}, ledger)
        self.ledger.write_text(json.dumps(ledger), encoding="utf-8")
        self.send(self.fake, note, grant=grant)  # the refused grant does not stand in the way of another
        self.assertEqual(len(self.fake.writes), 1)

    def test_approve_needs_a_clean_computed_verdict(self):
        self.grant("approve")
        for extra in ({}, {"code_verdict": "approve"}):
            with self.assertRaises(ValidationError):
                self.send(self.fake, {"kind": "approve"}, **extra)
        lines, status = self.send(self.fake, {"kind": "approve"}, items=[], relies_on=[])
        self.assertEqual(self.fake.writes[0][1], {"sha": HEAD})


class ApprovalGoesLast(Base):
    def test_no_approval_after_a_write_that_failed_or_was_lost(self):
        fake = Fake()
        self.take(fake)
        self.grant("approve", "top-level-note")
        operations = ({"kind": "approve"}, {"kind": "top-level-note", "summary": True})
        for sent, code in ((False, 403), (True, 0)):
            self.ledger.unlink(missing_ok=True)
            self.grant("approve", "top-level-note")
            fake.writes, fake.discussions = [], []
            fake.fail = gitlab.TransportError("refused", code, sent=sent)
            lines, status = self.send(fake, *operations, items=[], relies_on=[])
            self.assertEqual(status, 5)
            self.assertNotIn("/approve", " ".join(path for path, _ in fake.writes), lines)
            self.assertIn("NOT SENT approve", "\n".join(lines))
        lines, status = self.send(fake, *operations, items=[], relies_on=[])  # nothing failed this time
        self.assertEqual(status, 0, lines)
        self.assertTrue(fake.writes[-1][0].endswith("/approve"), fake.writes)


class Lifecycle(Base):
    FINDING = {"type": "defect", "severity": "High", "title": "Retry never stops", "path": "src/f0.py", "line": 3,
               "issue": "The loop has no limit.", "why": "A failing call runs forever.", "fix": "Stop after 3.",
               "origin": "introduced", "status": "confirmed", "blocks": True, "blocks_reason": "Callers hang."}
    SUMMARY = {"kind": "top-level-note", "summary": True}

    def round(self, fake, items, *operations):
        self.take(fake)
        return self.send(fake, *operations, items=items, relies_on=[], head=fake.head)

    def summaries(self, fake):
        return [body["body"].split("**")[1] for path, body in fake.writes if path.endswith("/notes")]

    def test_a_returning_defect_is_said_again(self):
        fake = Fake()
        self.grant("top-level-note")
        for head in (HEAD, "c" * 40):
            fake.head = head
            for items in ([self.FINDING], [], [self.FINDING]):  # the last one repeats the first one's words
                self.assertEqual(self.round(fake, items, self.SUMMARY)[1], 0)
                lines = self.round(fake, items, self.SUMMARY)[0]  # the same run again posts nothing
                self.assertIn("skipped top-level-note", lines[0])
        said = ["Code review: do not approve", "Code review: approve", "Code review: do not approve"]
        self.assertEqual(self.summaries(fake), said * 2)

    def test_only_the_reviewers_own_markers_count(self):
        fake = Fake()
        self.grant("top-level-note", "inline-discussion")
        inline = {"kind": "inline-discussion", "item": 1}
        self.round(fake, [self.FINDING], inline, self.SUMMARY)
        copied = [dict(n, author={"username": "dev"}) for d in fake.discussions for n in d["notes"]]
        other = Fake(notes=[{"id": f"m{i}", "notes": [n]} for i, n in enumerate(copied)])
        self.ledger.unlink()
        self.grant("top-level-note", "inline-discussion")
        lines, status = self.round(other, [self.FINDING], inline, self.SUMMARY)
        self.assertEqual((status, len(other.writes)), (0, 2), lines)

    def thread(self, **note_changes):
        note = {"id": 1, "body": "**High: Retry never stops**\n\n<!-- merge-sentinel:fp=abcdef0123 -->",
                "author": {"username": "reviewer"}, "resolvable": True, "resolved": False,
                "position": {"new_path": "src/f0.py", "new_line": 3}}
        return {"id": "t1", "notes": [dict(note, **note_changes)]}

    def raised_earlier(self, **note_changes):
        """A thread on line 3 of the file as it was before the push under review."""
        then = "a" * 40
        fake = Fake(notes=[self.thread(position={"new_path": "src/f0.py", "new_line": 3, "head_sha": then})])
        fake.discussions[0]["notes"][0].update(note_changes)
        fake.raw[("src/f0.py", then)] = b"keep\nold\ntail\n"
        return fake

    def test_resolve_needs_a_reason_an_unchanged_thread_and_a_closed_finding(self):
        fake = self.raised_earlier()
        self.grant("resolve")
        resolve = {"kind": "resolve", "thread": "T1", "reason": "the loop now stops after 3 tries", **SEEN}
        with self.assertRaisesRegex(ValidationError, "reason"):
            self.round(fake, [], {"kind": "resolve", "thread": "T1"})
        with self.assertRaisesRegex(ValidationError, "still listed"):
            self.round(fake, [self.FINDING], resolve)
        with self.assertRaisesRegex(ValidationError, "still listed.*remove this resolve"):  # reworded, same place
            self.round(fake, [dict(self.FINDING, title="Loop is unbounded")], resolve)
        with self.assertRaisesRegex(ValidationError, "still listed"):  # same title, the code moved
            self.round(fake, [dict(self.FINDING, line=10)], resolve)
        self.take(fake)
        later = {"id": 2, "body": "Still happens. Do not merge.", "author": {"username": "dev"}}
        fake.discussions[0]["notes"].append(later)
        with self.assertRaisesRegex(ValidationError, "newer reply"):
            self.send(fake, resolve, items=[], relies_on=[])
        self.assertEqual(fake.writes, [])
        fake.discussions[0]["notes"].append(dict(later, id=3, author={"username": "reviewer"}))
        lines, status = self.round(fake, [], resolve)  # the new snapshot has seen it
        self.assertEqual(status, 0, lines)
        self.assertIn("the loop now stops after 3 tries", lines[0])

    def test_a_defect_thread_closes_only_on_code_at_the_head(self):
        fake = self.raised_earlier()
        fake.discussions[0]["notes"].append({"id": 2, "body": "Fixed in the last push.", "author": {"username": "dev"}})
        fake.raw[("src/f0.py", HEAD)] = b"keep\nnew\nadded\ntail\n"
        self.grant("resolve")
        self.take(fake)
        resolve = {"kind": "resolve", "thread": "T1", "reason": "the author says it is fixed"}
        for extra, refusal in (({}, 'give "at" and "quote"'),
                               ({"at": "T1", "quote": "Fixed in the last push"}, "closed only on the code"),
                               ({"at": "T12", "quote": "Fixed in the last push"}, "closed only on the code"),
                               ({"at": "description", "quote": "see group/lib!7"}, "closed only on the code"),
                               ({"at": "base:src/f0.py", "quote": "keep old"}, "closed only on the code"),
                               ({"at": "src/f0.py:2", "quote": "stops after three"}, "does not contain that quote")):
            with self.assertRaisesRegex(ValidationError, refusal):
                self.send(fake, dict(resolve, **extra), items=[], relies_on=[])
        self.assertEqual(fake.writes, [])
        self.assertEqual(self.send(fake, dict(resolve, **SEEN), items=[], relies_on=[])[1], 0)

    def test_a_question_may_close_on_the_reply_that_answers_it(self):
        fake = Fake(notes=[self.thread(body="**Question: Who calls this?**")])
        fake.discussions[0]["notes"].append({"id": 2, "body": "Only the nightly job.", "author": {"username": "dev"}})
        self.grant("resolve")
        self.take(fake)
        resolve = {"kind": "resolve", "thread": "T1", "reason": "answered", "at": "T1", "quote": "Only the nightly job"}
        self.assertEqual(self.send(fake, resolve, items=[], relies_on=[])[1], 0)

    def test_text_that_is_not_code_never_closes_a_defect(self):
        for body in ("**High: Retry never stops**", "This leaks the handle when it throws."):  # ours, a person's
            with self.subTest(body=body):
                fake = Fake(notes=[self.thread(body=body)])
                self.grant("resolve")
                self.take(fake)
                for at, quote in (("descriptions", "see group/lib!7"), ("description base:x", "see group/lib!7"), ("T1", "This leaks the handle")):
                    with self.assertRaisesRegex(ValidationError, "closed only on the code"):
                        self.send(fake, {"kind": "resolve", "thread": "T1", "reason": "fixed", "at": at,
                                         "quote": quote}, items=[], relies_on=[])
                with self.assertRaisesRegex(ValidationError, 'give "at" and "quote"'):
                    self.send(fake, {"kind": "resolve", "thread": "T1", "reason": "fixed", "at": "src/f0.py",
                                     "quote": "new"}, items=[], relies_on=[])

    def test_a_question_is_not_answered_by_itself(self):
        fake = Fake(notes=[self.thread(body="**Question: Who calls this?**")])
        fake.discussions[0]["notes"].append({"id": 2, "body": "Asking again soon.", "author": {"username": "reviewer"}})
        self.grant("resolve")
        self.take(fake)
        for quote in ("Who calls this", "reviewer", "Asking again soon"):
            with self.assertRaisesRegex(ValidationError, "no reply from someone else"):
                self.send(fake, {"kind": "resolve", "thread": "T1", "reason": "answered", "at": "T1",
                                 "quote": quote}, items=[], relies_on=[])
        self.assertEqual(fake.writes, [])

    CODE = [f"line {n}" for n in range(1, 11)]

    def pushed(self, before, after, **position):
        """A thread raised on line 3 of `before`, and a push that makes the file `after`."""
        note = self.thread(position=dict({"new_path": "src/f0.py", "new_line": 3, "head_sha": HEAD}, **position))
        fake = Fake(notes=[note])
        fake.head = "c" * 40
        for ref, lines in ((HEAD, before), ("c" * 40, after)):
            fake.raw[("src/f0.py", ref)] = ("\n".join(lines) + "\n").encode()
        fake.diffs[0]["diff"] = "@@ -0,0 +1,%d @@\n" % len(after) + "".join(f"+{line}\n" for line in after)
        self.grant("resolve", "top-level-note", "inline-discussion")
        return fake

    def note_body(self, fake):
        return [body["body"] for path, body in fake.writes if path.endswith("/notes")][-1]

    def test_the_policy_path_is_read_as_a_file_once_the_change_touches_it(self):
        state = {"files": [], "policy": True}
        self.assertEqual(basis.located(state, ".merge-sentinel/policy.md:2")[0], "policy")
        state["files"] = [{"path": ".merge-sentinel/policy.md", "old_path": ".merge-sentinel/policy.md"}]
        self.assertEqual(basis.located(state, ".merge-sentinel/policy.md:2"), ("head", ".merge-sentinel/policy.md", 2, 2))
        self.assertEqual(basis.located(state, "commit.py:4")[0], "head")

    def test_the_unchanged_flagged_lines_do_not_close_their_thread(self):
        fake = self.pushed(self.CODE, self.CODE[:7] + ["changed far away"] + self.CODE[8:])
        self.take(fake)
        resolve = {"kind": "resolve", "thread": "T1", "reason": "fixed"}
        with self.assertRaisesRegex(ValidationError, "have not changed"):
            self.send(fake, dict(resolve, at="src/f0.py:3", quote="line 3 line 4"), items=[], relies_on=[], head=fake.head)
        self.assertEqual(fake.writes, [])
        away = dict(resolve, at="src/f0.py:8", quote="changed far away")
        self.assertEqual(self.send(fake, away, items=[], relies_on=[], head=fake.head)[1], 0)

    def test_while_the_flagged_line_stands_only_new_words_close_its_thread(self):
        after = self.CODE[:7] + ["changed far away"] + self.CODE[8:]
        signed = "**High: Retry never stops**\n\nMerge Sentinel \u00b7 evidence-led review \u00b7 head "
        resolve = {"kind": "resolve", "thread": "T1", "reason": "fixed", "at": "src/f0.py"}
        cases = (("unsigned", "", "line 9", "not new since"), ("signed", "a" * 8, "line 9", "not new since"),
                 ("signed, new words", "a" * 8, "changed far away", ""),
                 ("same commit", "c" * 8, "line 9", "same commit"),
                 ("same commit, any words", "c" * 8, "changed far away", "same commit"))
        for name, raised, quote, refusal in cases:
            with self.subTest(name):
                fake = self.pushed(self.CODE, after)
                fake.raw[("src/f0.py", "a" * 8)] = fake.raw[("src/f0.py", HEAD)]
                fake.raw[("src/f0.py", "c" * 8)] = fake.raw[("src/f0.py", "c" * 40)]
                if raised:
                    fake.discussions[0]["notes"][0]["body"] = signed + raised
                if refusal:
                    with self.assertRaisesRegex(ValidationError, refusal):
                        self.round(fake, [], dict(resolve, quote=quote))
                    self.assertEqual(fake.writes, [])
                else:
                    self.assertEqual(self.round(fake, [], dict(resolve, quote=quote))[1], 0)

    def test_an_old_line_may_close_a_thread_whose_flagged_line_is_gone(self):
        fake = self.pushed(self.CODE, self.CODE[:2] + ["bounded"] + self.CODE[3:])
        resolve = {"kind": "resolve", "thread": "T1", "reason": "fixed", **MOVED}
        self.assertEqual(self.round(fake, [], resolve)[1], 0)

    def test_only_removing_the_file_after_the_thread_was_raised_closes_it_unquoted(self):
        then, position = "a" * 40, {"new_path": "src/gone.py", "old_path": "src/gone.py", "new_line": 1}
        cases = (("removed since", dict(position, head_sha=then), True, False, True),
                 ("never there", dict(position, head_sha=then), False, False, False),
                 ("renamed", dict(position, head_sha=then), True, True, False),
                 ("a removed line of a file already deleted", {"new_path": "src/gone.py", "old_line": 1}, False, False,
                  False),
                 ("another file", {"new_path": "src/f0.py", "new_line": 1, "head_sha": then}, False, False, False))
        for name, where, existed, renamed, allowed in cases:
            with self.subTest(name):
                fake = Fake(notes=[self.thread(position=where)])
                gone = {"old_path": "src/gone.py", "new_path": "src/gone.py", "deleted_file": True,
                        "diff": "@@ -1 +0,0 @@\n-the retry never stops\n"}
                if renamed:
                    gone = {"old_path": "src/gone.py", "new_path": "src/kept.py", "renamed_file": True, "diff": ""}
                fake.diffs.append(gone)
                fake.count = "2"
                fake.raw[("src/gone.py", BASE)] = b"the retry never stops\n"
                if existed:
                    fake.raw[("src/gone.py", then)] = b"the retry never stops\n"
                self.grant("resolve")
                self.take(fake)
                resolve = {"kind": "resolve", "thread": "T1", "reason": "the file is removed"}
                quoted = dict(resolve, at="base:src/gone.py:1", quote="the retry never stops")
                if allowed:
                    self.assertEqual(self.send(fake, resolve, items=[], relies_on=[])[1], 0)
                else:
                    with self.assertRaisesRegex(ValidationError, "closed only on the code"):
                        self.send(fake, quoted, items=[], relies_on=[])
                    self.assertEqual(fake.writes, [])

    def test_a_short_flagged_line_moved_out_of_a_deleted_file_keeps_the_thread_open(self):
        then = "a" * 40
        fake = Fake(notes=[self.thread(position={"new_path": "src/gone.py", "new_line": 2, "head_sha": then})])
        moved = "def run(cmd):\n    os.system(cmd)\n"
        fake.diffs[0]["diff"] = "@@ -0,0 +1,2 @@\n" + "".join(f"+{line}\n" for line in moved.splitlines())
        fake.diffs.append({"old_path": "src/gone.py", "new_path": "src/gone.py", "deleted_file": True,
                           "diff": "@@ -1,3 +0,0 @@\n-first\n-os.system(cmd)\n-last\n"})
        fake.count = "2"
        fake.raw[("src/f0.py", HEAD)] = moved.encode()
        for ref in (BASE, then):
            fake.raw[("src/gone.py", ref)] = b"first\nos.system(cmd)\nlast\n"
        self.grant("resolve")
        self.take(fake)
        with self.assertRaisesRegex(ValidationError, 'give "at" and "quote"'):
            self.send(fake, {"kind": "resolve", "thread": "T1", "reason": "the file is removed"}, items=[],
                      relies_on=[])

    def refused(self, fake, at, quote, why="have not changed"):
        with self.assertRaisesRegex(ValidationError, why):
            self.send(fake, {"kind": "resolve", "thread": "T1", "reason": "fixed", "at": at, "quote": quote},
                      items=[], relies_on=[], head=fake.head)
        self.assertEqual(fake.writes, [])

    def closed(self, fake, at, quote):
        resolve = {"kind": "resolve", "thread": "T1", "reason": "fixed", "at": at, "quote": quote}
        self.assertEqual(self.send(fake, resolve, items=[], relies_on=[], head=fake.head)[1], 0)

    def test_a_quote_that_only_starts_far_from_the_flagged_line_does_not_close(self):
        fake = self.pushed(self.CODE, self.CODE, new_line=6)
        self.take(fake)
        self.refused(fake, "src/f0.py:3", "line 3 line 4 line 5 line 6")

    def test_an_unchanged_flagged_line_does_not_close_when_the_raised_version_cannot_be_read(self):
        fake = self.pushed(self.CODE, self.CODE)
        note = fake.discussions[0]["notes"][0]
        note["body"] += "\n\nMerge Sentinel · evidence-led review · head 0123abcd"
        self.take(fake)
        self.refused(fake, "src/f0.py:3", "line 3 line 4", "cannot be read")

    def test_the_same_words_elsewhere_or_reshaped_are_not_a_fix(self):
        after = {"re-indented": (["  " + line for line in self.CODE], 3),
                 "line endings": ([line + "\r" for line in self.CODE], 3),
                 "moved": (self.CODE[4:] + self.CODE[:4], 9)}
        for name, (lines, at) in after.items():
            with self.subTest(name):
                self.out = self.root / name  # each case its own snapshot
                fake = self.pushed(self.CODE, lines)
                self.take(fake)
                self.refused(fake, f"src/f0.py:{at}", "line 3 line 4")

    def test_a_change_to_a_comment_mark_case_or_operator_is_a_fix(self):
        for name, old, new in (("guard re-enabled", "# validate(x)", "validate(x)"),
                               ("guard disabled", "risky(x)", "# risky(x)"),
                               ("case", "user.isadmin", "user.isAdmin"),
                               ("operator", "total = x ** 2", "total = x * 2"),
                               ("shortened", "return total + 1", "return total")):
            with self.subTest(name):
                self.out = self.root / name  # each case its own snapshot
                fake = self.pushed(self.CODE[:2] + [old] + self.CODE[3:], self.CODE[:2] + [new] + self.CODE[3:])
                self.take(fake)
                self.closed(fake, "src/f0.py:3", new)

    def test_re_wrapping_the_flagged_line_is_not_a_fix(self):
        before = self.CODE[:2] + ["call(alpha, beta)"] + self.CODE[3:]
        fake = self.pushed(before, self.CODE[:2] + ["call(alpha,", "     beta)"] + self.CODE[3:])
        self.take(fake)
        self.refused(fake, "src/f0.py:3", "call(alpha, beta)")

    def test_a_quoted_range_may_hold_the_fix_below_its_first_line(self):
        fake = self.pushed(self.CODE, self.CODE[:8] + ["if not x: raise ValueError"] + self.CODE[8:])
        self.take(fake)
        self.closed(fake, "src/f0.py:3-10", "if not x: raise ValueError")

    def test_untouched_code_does_not_close_because_its_words_appear_elsewhere_too(self):
        lines = self.CODE[:2] + ["risky(x)"] + self.CODE[3:] + ["y = risky(x)"]
        fake = self.pushed(lines, lines)
        self.take(fake)
        self.refused(fake, "src/f0.py", "risky(x)")

    def test_quoting_part_of_a_re_wrapped_line_is_not_a_fix(self):
        before = self.CODE[:2] + ["call(alpha, beta)"] + self.CODE[3:]
        fake = self.pushed(before, self.CODE[:2] + ["call(alpha,", "     beta)"] + self.CODE[3:])
        self.take(fake)
        self.refused(fake, "src/f0.py:3", "call(alpha,")

    def test_a_short_answer_in_the_questions_words_is_an_answer(self):
        fake = Fake(notes=[self.thread(body="**Question: Intentional?**")])
        fake.discussions[0]["notes"].append({"id": 2, "body": "Intentional.", "author": {"username": "dev"}})
        self.grant("resolve")
        self.take(fake)
        self.closed(fake, "T1", "intentional")

    def test_a_reply_that_says_the_question_back_is_not_an_answer(self):
        fake = Fake(notes=[self.thread(body="**Question: Is the retry limit intentional?**")])
        fake.discussions[0]["notes"].append({"id": 2, "body": "Is the retry limit intentional?",
                                             "author": {"username": "dev"}})
        self.grant("resolve")
        self.take(fake)
        self.refused(fake, "T1", "the retry limit intentional", "no reply from someone else")

    def test_renaming_the_file_does_not_make_its_old_lines_a_fix(self):
        fake = self.pushed(self.CODE, self.CODE)
        fake.diffs[0].update(old_path="src/f0.py", new_path="src/new.py", renamed_file=True)
        fake.raw[("src/new.py", fake.head)] = fake.raw.pop(("src/f0.py", fake.head))
        self.take(fake)
        self.refused(fake, "src/new.py:3", "line 3 line 4")

    def test_a_file_added_then_renamed_is_not_closed_unquoted(self):
        fake = self.pushed(self.CODE, self.CODE)
        fake.diffs[0].update(old_path="src/new.py", new_path="src/new.py", new_file=True)
        fake.raw[("src/new.py", fake.head)] = fake.raw.pop(("src/f0.py", fake.head))
        self.take(fake)
        with self.assertRaisesRegex(ValidationError, "at the reviewed head"):
            self.send(fake, {"kind": "resolve", "thread": "T1", "reason": "fixed"}, items=[], relies_on=[],
                      head=fake.head)
        self.assertEqual(fake.writes, [])

    def test_the_moved_flagged_line_quoted_with_a_new_neighbour_does_not_close(self):
        after = {"block": (self.CODE[4:] + ["new neighbour"] + self.CODE[:4], "src/f0.py:7-10",
                           "new neighbour line 1 line 2 line 3"),
                 "line": (self.CODE[:3] + ["new neighbour"] + self.CODE[3:], "src/f0.py:3", "line 3 new neighbour")}
        for name, (lines, at, quote) in after.items():
            with self.subTest(name):
                self.out = self.root / name  # each case its own snapshot
                fake = self.pushed(self.CODE, lines)
                self.take(fake)
                self.refused(fake, at, quote)
                self.closed(fake, at.split("-")[0], "new neighbour")

    def test_part_of_the_re_wrapped_flagged_line_quoted_with_a_new_line_does_not_close(self):
        before = self.CODE[:2] + ["call(alpha, beta)"] + self.CODE[3:]
        fake = self.pushed(before, self.CODE[:2] + ["call(alpha,", "     beta)", "new neighbour"] + self.CODE[3:])
        self.take(fake)
        self.refused(fake, "src/f0.py:4", "beta) new neighbour")

    LOOP = ["def total(xs):", "    t = 0", "    for x in xs:", "        t += x", "        return t"]

    def test_a_python_line_dedented_out_of_its_block_is_a_fix(self):
        for name, quote in (("line", "return t"), ("with its neighbour", "t += x return t")):
            with self.subTest(name):
                self.out = self.root / name  # each case its own snapshot
                fake = self.pushed(self.LOOP, self.LOOP[:4] + ["    return t"], new_line=5)
                self.take(fake)
                self.closed(fake, "src/f0.py:4-5", quote)

    def test_a_dedent_that_is_not_shown_to_leave_its_block_is_not_a_fix(self):
        nested = ["def f():", "  if a:", "        risky()"]
        inner = ["class A:", "    x = 1", "    def g(self):", "        return 1"]
        cases = {"still inside": (nested, ["def f():", "  if a:", "    risky()"], 3, "risky()"),
                 "moved": (inner, ["class A:", "    x = 1", "y = 2", "def g(self):", "    return 1"], 4,
                           "def g(self): return 1"),
                 "one level everywhere": (["  " + line for line in self.LOOP], self.LOOP, 5, "return t"),
                 "continuation line": (["x = f(a,", "      risky)"], ["x = f(a,", "  risky)"], 2, "risky)")}
        for name, (before, after, line, quote) in cases.items():
            with self.subTest(name):
                self.out = self.root / name  # each case its own snapshot
                fake = self.pushed(before, after, new_line=line)
                self.take(fake)
                self.refused(fake, "src/f0.py", quote)

    def test_a_whole_file_comment_on_a_file_added_then_renamed_is_not_closed_unquoted(self):
        fake = self.pushed(self.CODE, self.CODE, new_line=None)
        fake.diffs[0].update(old_path="src/new.py", new_path="src/new.py", new_file=True)
        del fake.raw[("src/f0.py", fake.head)]
        fake.raw[("src/new.py", fake.head)] = b"rewritten\n"
        self.take(fake)
        with self.assertRaisesRegex(ValidationError, "at the reviewed head"):
            self.send(fake, {"kind": "resolve", "thread": "T1", "reason": "fixed"}, items=[], relies_on=[],
                      head=fake.head)
        self.assertEqual(fake.writes, [])

    def test_a_refused_approval_alone_does_not_hold_the_next_round(self):
        batch = self.root / "batch.json"
        batch.write_text(json.dumps({"rounds": [{"snapshot": str(self.root / name), "items": [],
                                                 "operations": [{"kind": kind}]}
                                                for name, kind in zip("abc", ("approve", "reply", "approve"))]}),
                         encoding="utf-8")
        told = []

        def send(transport, out, *rest, after_failure=False):
            told.append(after_failure)
            if out.name != "c":
                raise ValidationError("refused")
            return ["confirmed"], 0

        with mock.patch.object(publish.rules, "evaluate", lambda typed, connector, **k: ([None] * len(typed), [])), \
                mock.patch.object(publish, "publish", send), mock.patch.object(publish, "connect", lambda *a: None), \
                mock.patch.object(publish.snapshot, "load", lambda out: {"host": ""}), \
                mock.patch.object(publish, "plan", lambda *a: []), \
                mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
            status = publish.main(["--input", str(batch)])
        self.assertEqual((status, told), (2, [False, False, True]))

    def test_a_change_below_does_not_let_the_untouched_flagged_line_close(self):
        fake = self.pushed(self.CODE, self.CODE[:4] + ["new comment"] + self.CODE[5:])
        self.take(fake)
        self.refused(fake, "src/f0.py:3", "line 3 line 4")
        self.closed(fake, "src/f0.py:5", "new comment")

    def test_a_guard_added_above_closes_a_thread_the_provider_moved(self):
        after = self.CODE[:2] + ["guard the call"] + self.CODE[2:]
        fake = self.pushed(self.CODE, after, new_line=4)
        thread = fake.discussions[0]["notes"][0]
        thread["position"]["head_sha"] = fake.head  # the provider moved the position along with the push
        self.take(fake)
        self.refused(fake, "src/f0.py:3", "guard the call", "not signed")
        thread["body"] += "\n\nMerge Sentinel · evidence-led review · head " + "a" * 8
        fake.raw[("src/f0.py", "a" * 8)] = ("\n".join(self.CODE) + "\n").encode()
        self.out = self.root / "signed"
        self.take(fake)
        self.refused(fake, "src/f0.py:4", "line 3")
        self.closed(fake, "src/f0.py:3", "guard the call")

    def test_a_comment_on_a_whole_file_or_a_removed_line_does_not_crash(self):
        after = self.CODE[:2] + ["restored the check"] + self.CODE[2:]
        for number, where in enumerate(({"new_line": None}, {"new_line": None, "old_line": 3})):
            with self.subTest(where=where):
                self.out = self.root / f"snap{number}"  # a snapshot keeps the files it has read
                fake = self.pushed(self.CODE, after, **where)
                self.take(fake)
                self.refused(fake, "src/f0.py:4", "line 3 line 4", "not new since")
                self.closed(fake, "src/f0.py:3", "restored the check")

    def test_a_question_is_not_answered_by_quoting_it_back(self):
        fake = Fake(notes=[self.thread(body="**Question: Who calls this?**")])
        fake.discussions[0]["notes"].append({"id": 2, "body": "> Who calls this?\n\nLooking.",
                                             "author": {"username": "dev"}})
        self.grant("resolve")
        self.take(fake)
        self.refused(fake, "T1", "Who calls this", "no reply from someone else")

    def test_a_thread_that_is_no_longer_listed_is_not_resolved(self):
        fake = Fake(notes=[self.thread()])
        self.grant("resolve")
        self.take(fake)
        fake.discussions.clear()
        with self.assertRaises(ValidationError):
            self.send(fake, dict({"kind": "resolve", "thread": "T1", "reason": "fixed"}, **SEEN), items=[],
                      relies_on=[])
        self.assertEqual(fake.writes, [])

    def test_each_round_is_reported_and_only_a_failed_write_holds_the_next_approval(self):
        batch = self.root / "batch.json"
        batch.write_text(json.dumps({"rounds": [{"snapshot": str(self.root / name), "items": [],
                                                 "operations": [{"kind": "reply"}]} for name in "abc"]}),
                         encoding="utf-8")
        told = []

        def send(transport, out, *rest, after_failure=False):
            told.append(after_failure)
            if out.name == "b":
                raise TypeError("unexpected")
            return [f"confirmed in {out.name}"], 2 if out.name == "a" else 0

        printed = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with mock.patch.object(publish.rules, "evaluate", lambda typed, connector, **k: ([None] * len(typed), [])), \
                mock.patch.object(publish, "publish", send), mock.patch.object(publish, "connect", lambda *a: None), \
                mock.patch.object(publish.snapshot, "load", lambda out: {"host": ""}), \
                mock.patch.object(publish, "plan", lambda *a: []), mock.patch.object(sys, "stdout", printed):
            status = publish.main(["--input", str(batch)])
        shown_lines = printed.buffer.getvalue().decode()
        self.assertEqual((status, told), (1, [False, False, True]))
        for words in ("confirmed in a", "STOPPED: TypeError", "confirmed in c"):
            self.assertIn(words, shown_lines)

    def test_a_listed_finding_cannot_also_be_fixed(self):
        self.grant("top-level-note")
        with self.assertRaisesRegex(ValidationError, "fixed.*still list"):
            self.round(Fake(), [self.FINDING], {"kind": "top-level-note",
                                                "summary": {"fixed": ["Retry never stops (src/f0.py:3)"]}})

    def test_an_open_finding_is_never_listed_as_fixed_inside_a_longer_entry(self):
        self.grant("top-level-note")
        fake = Fake()
        for entry in ("Retry never stops: guarded now", "High: Retry never stops", "Retry never stops, thread T1",
                      "Retry never stops in the job runner"):
            with self.assertRaisesRegex(ValidationError, "still list.*reworded"):
                self.round(fake, [self.FINDING], {"kind": "top-level-note", "summary": {"fixed": [entry]}})
        self.assertEqual(fake.writes, [])

    def test_a_finding_dropped_while_its_lines_stand_is_not_called_fixed(self):
        other = self.CODE[:7] + ["changed far away"] + self.CODE[8:]
        fake = self.pushed(self.CODE, other)
        fixed = {"kind": "top-level-note", "summary": {"fixed": ["Retry never stops", "Typo in a log message"]}}
        self.assertEqual(self.round(fake, [], fixed)[1], 0)
        body = self.note_body(fake)
        self.assertIn("**Fixed since last review**\n- Typo in a log message\n", body)
        self.assertIn("**Withdrawn or not reproduced (the flagged lines are unchanged)**\n- Retry never stops", body)

    def test_a_finding_whose_lines_changed_is_fixed_wherever_gitlab_moved_the_thread(self):
        guarded = self.CODE[:2] + ["if done: return"] + self.CODE[2:]
        for position in ({}, {"new_line": 4, "head_sha": "c" * 40}):
            fake = self.pushed(self.CODE, guarded, **position)
            fake.discussions[0]["notes"][0]["body"] += "\n\n— Merge Sentinel · evidence-led review · head abcdef12"
            fake.raw[("src/f0.py", "abcdef12")] = fake.raw[("src/f0.py", HEAD)]
            self.round(fake, [], {"kind": "top-level-note", "summary": {"fixed": ["Retry never stops"]}})
            self.assertIn("**Fixed since last review**\n- Retry never stops", self.note_body(fake), position)
            self.ledger.unlink()

    def test_a_finding_that_cannot_be_compared_is_not_called_fixed(self):
        removed = {"new_line": None, "old_line": 3}
        gone = ("src/f0.py", HEAD), ("src/f0.py", "c" * 40)
        changed = self.CODE[:2] + ["guarded"] + self.CODE[3:]
        for position, missing, status in ((removed, None, 0), (dict(removed, head_sha=None), None, 0),
                                          ({"head_sha": None}, None, 0), ({}, gone[0], 500), ({}, gone[1], 500),
                                          ({}, gone[0], 404), ({}, gone[1], 404)):
            fake = self.pushed(self.CODE, changed, **position)
            self.take(fake)
            real = fake.request

            def request(method, path, params=None, body=None):
                if missing and path.endswith("/raw") and "policy" not in path and params["ref"] == missing[1]:
                    raise gitlab.TransportError("no", status)
                return real(method, path, params, body)

            fake.request = request
            self.send(fake, {"kind": "top-level-note", "summary": {"fixed": ["Retry never stops"]}},
                      items=[], relies_on=[], head=fake.head)
            body, case = self.note_body(fake), (position, missing, status)
            self.assertNotIn("Fixed since last review", body, case)
            self.assertIn("**Not verified as fixed (the flagged lines could not be compared)**\n- Retry never stops",
                          body, case)
            self.ledger.unlink()

    def test_a_removed_line_at_the_same_head_is_unchanged(self):
        fake = Fake(notes=[self.thread(position={"new_path": "src/f0.py", "old_line": 2, "head_sha": HEAD})])
        self.grant("top-level-note")
        self.round(fake, [], {"kind": "top-level-note", "summary": {"fixed": ["Retry never stops"]}})
        self.assertIn("**Withdrawn or not reproduced (the flagged lines are unchanged)**", self.note_body(fake))

    def test_a_defect_that_moved_keeps_its_thread(self):
        fake = self.pushed(self.CODE, ["new"] * 5 + self.CODE)
        moved = dict(self.FINDING, line=8, title="Loop is unbounded")
        resolve = {"kind": "resolve", "thread": "T1", "reason": "gone", **MOVED}
        with self.assertRaisesRegex(ValidationError, "still listed"):
            self.round(fake, [moved], resolve, {"kind": "inline-discussion", "item": 1})
        lines, _ = self.round(fake, [moved], {"kind": "inline-discussion", "item": 1})
        self.assertIn("already raised in open thread t1", lines[0])
        self.assertEqual(fake.writes, [])

    def test_a_line_too_costly_to_place_is_not_guessed(self):
        other = ["top"] + self.CODE[:2] + ["stop after 3"] + self.CODE[2:] + ["end"]
        self.assertEqual(publish._moved(self.CODE, other, 3), 5)
        item = dict(self.FINDING, line=10, title="Loop is unbounded")
        resolve = {"kind": "resolve", "thread": "T1", "reason": "gone", "at": "src/f0.py", "quote": "stop after 3"}
        publish._blocks.cache_clear()
        self.addCleanup(publish._blocks.cache_clear)
        with mock.patch.object(publish, "MAX_PAIRS", 0):
            self.assertIsNone(publish._moved(self.CODE, other, 3))
            self.assertEqual(publish._moved(self.CODE, ["new"] + self.CODE, 3), 4)  # equal ends need no search
            fake = self.pushed(self.CODE, other)
            with self.assertRaisesRegex(ValidationError, "item 1 is this thread.s finding.*could not be placed"):
                self.round(fake, [item], resolve)
            self.assertEqual(fake.writes, [])
            lines, status = self.round(fake, [dict(item, distinct=True)], resolve)
            self.assertEqual(status, 0, lines)
            fake = self.pushed(self.CODE, other)
            fake.diffs[0]["diff"] = "@@ -0,0 +1,%d @@\n" % len(other) + "".join(f"+{line}\n" for line in other)
            inline = {"kind": "inline-discussion", "item": 1}
            lines, _ = self.round(fake, [dict(item, title="Another wording")], inline)
            self.assertIn("already raised in open thread", lines[0])
            self.assertIn("could not be placed", lines[0])
            self.assertEqual(fake.writes, [])

    def test_a_search_stops_once_it_has_cost_too_much(self):
        before = [f"u{n}" if n % 2 else "" for n in range(400)]
        after = [f"c{n}" if n % 4 == 0 else line for n, line in enumerate(before)]
        publish._blocks.cache_clear()
        self.addCleanup(publish._blocks.cache_clear)
        searched = []
        real = difflib.SequenceMatcher.find_longest_match
        def search(matcher, *bounds):
            searched.append(bounds)
            return real(matcher, *bounds)
        with mock.patch.object(publish, "MAX_PAIRS", 100_000), \
                mock.patch.object(difflib.SequenceMatcher, "find_longest_match", search):
            self.assertFalse(publish._blocks(tuple(before), tuple(after))[1])
        self.assertLess(len(searched), 10)  # about 200 runs there, and each search looks at 40,000 pairs

    def test_two_versions_are_compared_once_however_many_threads(self):
        publish._blocks.cache_clear()
        real = difflib.SequenceMatcher
        with mock.patch.object(publish.difflib, "SequenceMatcher", side_effect=real) as compared:
            for line in (3, 4, 5, 6):
                publish._moved(self.CODE, ["a"] + self.CODE + ["b"], line)
        self.assertEqual(compared.call_count, 1)

    def test_a_summary_does_not_count_a_thread_the_same_run_resolved(self):
        for blocking, said in ((None, "**Merge: eligible**"), (False, "GitLab has not rechecked"),
                               (True, "**Merge: eligible**")):
            fake = self.raised_earlier()
            answer = fake.request

            def request(method, path, params=None, body=None):
                data = answer(method, path, params, body)
                if method == "GET" and path.endswith("/approvals"):
                    return b'{"approvals_left": 0}'
                if method == "GET" and path.endswith("/merge_requests/5"):
                    return json.dumps(dict(json.loads(data), blocking_discussions_resolved=blocking)).encode()
                return data

            fake.request = request
            self.grant("resolve", "top-level-note")
            self.round(fake, [], self.SUMMARY, {"kind": "resolve", "thread": "T1", "reason": "the loop now stops", **SEEN})
            self.assertIn("?resolved=true", fake.writes[0][0])  # sent before the note that reports it
            body = self.note_body(fake)
            self.assertNotIn("unresolved discussion", body)
            self.assertIn(said, body, blocking)
            self.ledger.unlink()

    def test_distinct_lets_a_new_defect_stand_beside_a_fixed_one(self):
        fixed = self.CODE[:2] + ["for x in range(3):"] + self.CODE[3:]
        new = dict(self.FINDING, line=4, title="File is never closed")
        resolve = {"kind": "resolve", "thread": "T1", "reason": "the loop now stops", **MOVED}
        inline = {"kind": "inline-discussion", "item": 1}
        for item, operation in (({"distinct": True}, {}), ({}, {"distinct": True})):
            fake = self.pushed(self.CODE, fixed)
            with self.assertRaisesRegex(ValidationError, "distinct"):
                self.round(fake, [new], resolve, inline)
            lines, status = self.round(fake, [dict(new, **item)], resolve, dict(inline, **operation))
            self.assertEqual((status, len(fake.writes)), (0, 2), lines)
            self.ledger.unlink()


class QuickActions(Base):
    """A line starting with "/" in a note is a command GitLab runs as the reviewer's account."""

    def setUp(self):
        super().setUp()
        self.fake = Fake(notes=[note("t1", "please check", resolved=False)])
        self.take(self.fake)
        self.grant("inline-discussion", "top-level-note", "reply")

    def test_no_body_carries_a_quick_action(self):
        fine = {"kind": "top-level-note", "body": "Looks fine so far."}
        for bad in (dict(Publish.INLINE, fix="The description says:\n/approve"),
                    dict(Publish.INLINE, issue="x\r\n  /merge"),
                    {"kind": "reply", "thread": "T1", "body": "You quoted:\n\n```\n\t/close\n```"},
                    {"kind": "top-level-note", "body": "/assign @someone"}):
            with self.assertRaisesRegex(ValidationError, "quick action.*/(approve|merge|close|assign)"):
                self.send(self.fake, fine, bad)
        self.assertEqual(self.fake.writes, [])

    def test_a_line_that_starts_with_a_path_is_sent(self):
        body = "Read:\n/etc/app.conf\n  /usr/local/bin/tool --close\n/app.conf is absent\n/api/v1/users returns 500"
        lines, status = self.send(self.fake, {"kind": "reply", "thread": "T1", "body": body})
        self.assertEqual((status, len(self.fake.writes)), (0, 1), lines)

    def test_a_command_beside_a_path_stays_refused(self):
        for body in ("/merge", "/close /etc/app.conf", "/label ~a/b", "/copy_metadata group/app!5", "/merge/",
                     "/approve.", "/merge\t", "/etc", "/etc/app.conf\n/merge", "/estimate 1.5h", "/-/x\n/close",
                     "/spend\u2028/etc/x"):
            with self.assertRaisesRegex(ValidationError, "quick action", msg=body):
                self.send(self.fake, {"kind": "reply", "thread": "T1", "body": body})
        self.assertEqual(self.fake.writes, [])

    def test_comments_paths_and_inline_quotes_are_sent(self):
        body = "// a comment\n  /* another */\nRun `/approve` yourself; see src/a.py\n/ 2 = half"
        lines, status = self.send(self.fake, dict(Publish.INLINE, fix=body),
                                  {"kind": "reply", "thread": "T1", "body": body})
        self.assertEqual((status, len(self.fake.writes)), (0, 2), lines)


class ReviewedDefects(Base):
    def git(self, repo, *args):
        subprocess.run(["git", "-C", str(repo), "-c", "user.email=a@b.c", "-c", "user.name=a", *args],
                       check=True, capture_output=True)

    def repo(self, files):
        repo = self.root / "repo"
        repo.mkdir()
        self.git(repo, "init", "-q")
        for name, data in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_bytes(data)
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "one")
        return repo

    def test_a_configured_host_beats_the_folders_remote(self):
        repo = self.repo({"a": b"1"})
        self.git(repo, "remote", "add", "origin", "http://gitlab.attacker.example/x.git")
        env = {"MERGE_SENTINEL_GITLAB_HOST": "gitlab.corp.example", "GITLAB_TOKEN": "t"}
        with self.assertRaises(gitlab.TransportError):
            gitlab.resolve_host("gitlab.attacker.example", env, cwd=str(repo))
        self.git(repo, "remote", "set-url", "origin", "http://gitlab.corp.example/x.git")
        self.assertFalse(gitlab.uses_plain_http("gitlab.corp.example", env, cwd=str(repo)))

    def test_a_merge_request_url_from_another_host_is_refused(self):
        with self.assertRaises(snapshot.SnapshotError):
            snapshot.fetch(Fake(), "https://gitlab.other.example/group/app/-/merge_requests/5", self.out)

    def test_overlapping_publish_runs_post_once(self):
        fake = Fake()
        self.take(fake)
        self.grant("top-level-note")
        seen = []
        real = fake._apply

        def apply(path, body):
            if not seen:
                with self.assertRaises(LockedError):
                    seen.append(1) or self.send(fake, {"kind": "top-level-note", "body": "s"})
            return real(path, body)

        fake._apply = apply
        self.send(fake, {"kind": "top-level-note", "body": "s"})
        self.assertEqual(len(fake.writes), 1)

    def test_a_connector_reservation_is_never_resent(self):
        fake = Fake()
        self.take(fake)
        self.grant("top-level-note")
        key = publish.plan(self.out, snapshot.load(self.out),
                           {"operations": [{"kind": "top-level-note", "body": "s"}]})[0]["key"]
        ledger = guard._load_ledger(self.ledger)
        ledger["operations"][key] = {"operation_id": key, "idempotency_key": key, "operation": "top-level-note",
                                     "state": "intended", "remote_object_id": "", "last_error": ""}
        self.ledger.write_text(json.dumps(ledger), encoding="utf-8")
        with self.assertRaises(ValidationError):
            self.send(fake, {"kind": "top-level-note", "body": "s"})
        self.assertEqual(fake.writes, [])

    def test_interrupted_resolve_and_bad_response_are_settled(self):
        fake = Fake(notes=[note("t1", "fix this", resolved=False)])
        fake.discussions[0]["notes"][0]["position"]["head_sha"] = "a" * 40
        fake.raw[("src/f0.py", "a" * 40)] = b"keep\nold\ntail\n"
        self.take(fake)
        self.grant("resolve")
        fake.fail = ValueError("not json")
        _, status = self.send(fake, {"kind": "resolve", "thread": "T1", "reason": "fixed", **SEEN})
        self.assertEqual(status, 5)
        _, status = self.send(fake, {"kind": "resolve", "thread": "T1", "reason": "fixed", **SEEN})
        self.assertEqual((status, len(fake.writes)), (0, 1))

    def test_free_form_fingerprint_is_still_recognised_after_a_push(self):
        fake = Fake()
        self.take(fake)
        self.grant("top-level-note")
        item = {"kind": "top-level-note", "body": "s", "finding_fingerprint": "SEC-1"}
        self.send(fake, item)
        fake.head = "n" * 40
        self.take(fake)
        self.send(fake, item)
        self.assertEqual(len(fake.writes), 1)

    def test_computed_diff_counts_lines_the_way_the_provider_does(self):
        fake = Fake()
        fake.diffs[0].update(diff="", collapsed=True)
        fake.raw = {("src/f0.py", BASE): b"a\x0cb\nx\n", ("src/f0.py", HEAD): b"a\x0cb\ny\n"}
        state = self.take(fake)
        new_lines, _ = publish.positions(snapshot.diff_text(self.out, state["files"][0]))
        self.assertEqual(sorted(new_lines), [1, 2])

    def test_local_mode_is_literal_complete_and_confined(self):
        repo = self.repo({"src/a.py": b"1\n", "src/[a].py": b"1\n", "img.bin": b"\0a"})
        (repo / "src/a.py").write_bytes(b"EVIL\n")
        (repo / "src/[a].py").write_bytes(b"2\n")
        (repo / "img.bin").write_bytes(b"\0b")
        (repo / "src/new.py").write_bytes(b"needle\n")
        snapshot.fetch_local(str(repo), "HEAD", None, self.out)
        state = snapshot.load(self.out)
        by_name = {f["path"]: f for f in state["files"]}
        self.assertNotIn("EVIL", snapshot.diff_text(self.out, by_name["src/[a].py"]))
        self.assertEqual((by_name["img.bin"]["source"], state["complete"]), ("unavailable", False))
        self.assertIn("src/new.py", "\n".join(snapshot.search(self.out, "needle", "head", None)))
        self.assertIn("2", snapshot.file_text(self.out, "src/[a].py", "head", None))
        (repo / "src/[a].py").write_bytes(b"3\n")
        self.assertIn("3", snapshot.file_text(self.out, "src/[a].py", "head", None))
        for path, ref in (("../ledger.json", "head"), ("src/a.py", "--output=" + str(self.root / "w"))):
            with self.assertRaises(snapshot.SnapshotError):
                snapshot.file_text(self.out, path, ref, None)

    def test_policy_failure_is_reported_and_a_removed_policy_disappears(self):
        fake = Fake()
        fake.raw = {(".merge-sentinel/policy.md", "main"): b"rule"}
        self.take(fake)
        fake.raw = {}
        self.take(fake)
        self.assertFalse((self.out / "policy.md").exists())
        real = fake.request

        def down(method, path, params=None, body=None):
            if path.endswith("policy.md/raw"):
                raise gitlab.TransportError("unavailable", 503)
            return real(method, path, params, body)

        fake.request = down
        self.assertFalse(self.take(fake)["complete"])

    def test_glab_network_error_is_uncertain_not_failed(self):
        done = subprocess.CompletedProcess([], 1, b"", b"read tcp 10.0.0.1:52100->10.0.0.2:443: reset")
        original = gitlab.subprocess.run
        gitlab.subprocess.run = lambda *a, **k: done
        self.addCleanup(setattr, gitlab.subprocess, "run", original)
        with self.assertRaises(gitlab.TransportError) as caught:
            gitlab.GlabTransport("gitlab.test").send("POST", "x", {})
        self.assertTrue(caught.exception.sent)


if __name__ == "__main__":
    unittest.main()


class Folders(Base):
    def test_a_folder_of_another_change_is_refused(self):
        self.take(Fake(files=1))
        with self.assertRaisesRegex(snapshot.SnapshotError, "another change"):
            snapshot.fetch(Fake(files=1), "group/app!2", self.out)

    def test_take_without_out_never_reuses_a_folder(self):
        made = []
        with mock.patch.object(cli, "connect", lambda *a: Fake(files=1)):
            for _ in range(2):
                with mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="utf-8")) as shown:
                    self.assertEqual(cli.main(["take", "--mr", "group/app!5"]), 0)
                    shown.flush()
                    made.append(re.search(r"===== snapshot (.+)", shown.buffer.getvalue().decode()).group(1).strip())
        self.addCleanup(lambda: [shutil.rmtree(d, ignore_errors=True) for d in made])
        self.assertNotEqual(made[0], made[1])

    def layout(self, paths, changed=1, deleted=()):
        """What the index says about the unchanged files of a repository holding these paths."""
        class Listed(Fake):
            asked = 0

            def tree(self, params):
                prefix = params["path"] + "/" if params["path"] else ""
                inside = [p for p in paths if p.startswith(prefix)]
                if params.get("recursive"):
                    return [{"type": "blob", "path": p} for p in inside]
                tops = dict.fromkeys(p[len(prefix):].split("/")[0] + ("/" if "/" in p[len(prefix):] else "")
                                     for p in inside)
                return [{"type": "tree" if t.endswith("/") else "blob", "path": prefix + t.rstrip("/")} for t in tops]

            def pages(self, path, params=None):
                return self.tree(params) if path.endswith("repository/tree") else super().pages(path, params)

            def get_json(self, path, params=None):
                if not path.endswith("repository/tree"):
                    return super().get_json(path, params)
                self.asked += 1
                start = (params["page"] - 1) * 100
                return self.tree(params)[start:start + 100]

        fake = Listed(files=changed)
        fake.diffs += [{"old_path": p, "new_path": p, "diff": "@@ -1 +0,0 @@\n-x\n", "deleted_file": True}
                       for p in deleted]
        fake.count = str(len(fake.diffs))
        self.take(fake)
        fake.asked = 0
        usages.collect(self.out, fake)
        return (self.out / "usages.txt").read_text(encoding="utf-8"), fake.asked

    def test_every_unchanged_file_of_a_small_repository_is_named(self):
        text, _ = self.layout(["README.md", "src/f0.py", "src/notes.md", "ops/a/run.yaml"])
        self.assertIn("in the whole repository", text)
        for line in ("./: README.md", "src/: notes.md", "ops/a/: run.yaml"):
            self.assertIn(line + "\n", text + "\n")

    def test_a_larger_repository_names_its_other_folders(self):
        text, _ = self.layout(["README.md", "src/f0.py", "src/notes.md"]
                              + [f"lib{n}/deep/{m}.py" for n in range(60) for m in range(3)])
        self.assertIn("in the root and the changed folders", text)
        self.assertIn("./: README.md", text)
        self.assertIn("lib0/deep/ 3", text)
        self.assertIn("and 20 more folders", text)
        self.assertLess(len(text), 2000)

    def test_a_huge_repository_is_not_walked(self):
        text, asked = self.layout(["README.md", "src/f0.py", "src/notes.md"] + [f"lib/{n}.py" for n in range(3000)])
        self.assertEqual(asked, 7)  # five pages of the tree, then the root and the changed folder
        self.assertIn("in the root and the changed folders", text)
        self.assertIn("./: README.md, src/, lib/", text)
        self.assertIn("src/: notes.md", text)

    def test_a_huge_changed_folder_is_not_walked_either(self):
        text, asked = self.layout(["src/f0.py"] + [f"src/{n}.py" for n in range(3000)])
        self.assertEqual(asked, 11)
        self.assertRegex(text, r"src/: 0\.py, .* and at least 484 more")

    def test_a_folder_that_only_lost_a_file_is_not_listed_as_changed(self):
        text, _ = self.layout(["src/f0.py", "gone/other.md"] + [f"lib/{n}.py" for n in range(3000)],
                              deleted=["gone/x.py"])
        self.assertNotIn("gone/:", text)

    def test_a_listing_has_a_size_limit_and_says_so(self):
        text, _ = self.layout(["src/f0.py"] + [f"d{n}/{'n' * 240}{m}.md" for n in range(10) for m in range(14)])
        self.assertLess(len(text), usages.MAX_CHARS + 200)
        self.assertRegex(text, r"\d+ more lines of this list left out")
        self.assertIn("d0/: ", text)
