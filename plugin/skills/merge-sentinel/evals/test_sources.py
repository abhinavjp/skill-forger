"""Cited requirement sources, evidence completeness, approval basis and review-only mode."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import publish  # noqa: E402
from reviewlib import capability, shown, snapshot, sources, verdict  # noqa: E402
from reviewlib.models import ValidationError  # noqa: E402
from test_snapshot import HEAD, Base, Fake  # noqa: E402

DOC = "# Fees\n\nThe fee is 64.\nWhether late sign-ups pay less is a cabinet decision. Cabinet has not decided it.\n"
DEFECT = {"type": "defect", "severity": "High", "title": "Settles an open fee", "path": "src/f0.py", "line": 3,
          "issue": "It halves the fee.", "why": "Nobody approved that fee.", "fix": "Wait for the decision.",
          "origin": "introduced", "status": "confirmed", "blocks": True, "blocks_reason": "Members pay the wrong fee."}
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
        return verdict.evaluate([dict({"relies_on": []}, **dict(batch, snapshot=str(self.out), items=list(items)))], lambda state: self.fake)

    def test_a_document_the_description_cites_is_shown(self):
        self.assertEqual([(s["path"], s["inline"]) for s in sources.load(self.out)], [("docs/fees.md", True)])
        self.assertIn("The fee is 64.", "\n".join(snapshot.index(self.out)))
        self.assertEqual(sources.unread(self.out), ["docs/fees.md"])
        self.show(self.out)
        self.assertEqual(sources.unread(self.out), [])

    def test_a_git_lfs_pointer_is_not_review_evidence(self):
        pointer = ("version https://git-lfs.github.com/spec/v1\noid sha256:" + "a" * 64 + "\nsize 4096\n")
        fake = Fake()
        fake.diffs = [{"old_path": "data/t.bin", "new_path": "data/t.bin",
                       "diff": "@@ -0,0 +1,3 @@\n+" + pointer.replace("\n", "\n+").rstrip("+")}]
        state = self.take(fake)
        sources.collect(self.out, fake)
        self.assertFalse(state["complete"])
        self.assertIn("Git LFS pointer", state["problems"][0])
        results, problems = verdict.evaluate([{"snapshot": str(self.out), "relies_on": [], "items": [],
                                               "facts": {"D1": "not relevant: named as background"}}], lambda s: fake)
        self.assertEqual(problems, [])
        self.assertFalse(results[0]["approve_allowed"])

    def test_a_long_cited_document_must_be_read_before_approval(self):
        self.fake.raw[("docs/fees.md", HEAD)] = (DOC + "x" * 4000).encode()
        shutil.rmtree(self.out / "files")  # the short copy was cached
        sources.collect(self.out, self.fake)
        results, _ = self.evaluate(ADVISORY)
        self.assertEqual((results[0]["approve_allowed"], results[0]["code_verdict"]), (False, "incomplete"))
        self.assertIn("docs/fees.md (cited as a requirement, not read)", results[0]["holds"][0]["why"])
        opened = [snapshot.file_item(self.out, "docs/fees.md", "head", self.fake)]
        self.assertFalse(self.evaluate(ADVISORY)[0][0]["approve_allowed"], "fetched, not printed")
        shown.record([self.out], opened, snapshot.BUDGET, 1)
        results, _ = self.evaluate(ADVISORY)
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
        return verdict.evaluate([dict({"relies_on": []}, **dict(batch, snapshot=str(self.out), items=list(items)))], lambda state: self.fake)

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

    def test_a_merged_one_asks_nothing_and_an_unreadable_one_does(self):
        sources.collect(self.out, self.fake)  # the fake answers every merge request with no state
        self.assertIn("could not be read", sources.references(self.out)[0]["title"])
        with mock.patch.object(self.fake, "get_json", lambda *a: {"state": "merged"}):
            sources.collect(self.out, self.fake)
        self.assertEqual(sources.references(self.out), [])


class ReviewOnly(Base):
    def setUp(self):
        super().setUp()
        self.fake = Fake()
        self.take(self.fake)

    def result(self, env):
        with mock.patch.dict(os.environ, env, clear=True):
            results, problems = verdict.evaluate(
                [{"snapshot": str(self.out), "relies_on": [], "items": []}], lambda state: self.fake)
        self.assertEqual(problems, [])
        return results[0]

    def test_a_host_that_has_not_passed_the_approval_tests_reviews_only(self):
        result = self.result({})
        self.assertEqual(result["code_verdict"], "approve")
        self.assertFalse(result["approve_allowed"])
        self.assertIn("review-only", result["approve_blockers"][0])
        self.assertIn("review-only", verdict.render(result))

    def test_approval_is_off_on_every_host_until_the_user_turns_it_on(self):
        self.assertFalse(self.result({"CLAUDECODE": "1"})["approve_allowed"])
        self.assertTrue(self.result({"MERGE_SENTINEL_APPROVAL": "allow"})["approve_allowed"])

    def test_the_user_can_force_review_only_anywhere(self):
        self.assertFalse(self.result({"CLAUDECODE": "1", "MERGE_SENTINEL_REVIEW_ONLY": "1"})["approve_allowed"])

    def test_the_publisher_refuses_the_approval_in_review_only_mode(self):
        self.grant("approve")
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValidationError, "approve refused.*review-only"):
                self.send(self.fake, {"kind": "approve"}, items=[], relies_on=[])
        self.assertEqual(self.fake.writes, [])
        self.assertTrue(capability.review_only_reason({"CLAUDECODE": "1"}))


class Evidence(Base):
    def rounds(self, items, **extra):
        return [dict({"snapshot": str(self.out), "items": items}, **extra)]

    def shows(self, fake, budget=20000):
        items = snapshot.index(self.out, True)
        for number in range(1, len(snapshot.paginate(items, budget)) + 1):
            shown.record([self.out], items, budget, number)

    def test_a_result_needs_every_diff_printed_or_opened(self):
        fake = Fake()
        self.take(fake)
        shutil.rmtree(self.out / "seen")
        items = snapshot.index(self.out, False)
        shown.record([self.out], items, 20000, 1)  # the map only, no diffs
        _, problems = verdict.evaluate(self.rounds([], relies_on=[]), lambda s: fake)
        self.assertIn("diff was never printed", problems[0])
        self.shows(fake)
        results, problems = verdict.evaluate(self.rounds([], relies_on=[]), lambda s: fake)
        self.assertEqual((problems, results[0]["code_verdict"]), ([], "approve"))

    def test_an_approval_says_what_it_relies_on_and_the_quote_must_exist(self):
        fake = DocFake(description="Timeouts are in seconds.")
        self.take(fake)
        evaluate = lambda **extra: verdict.evaluate(self.rounds([], **extra), lambda s: fake)
        self.assertIn("relies_on", evaluate()[1][0])
        good = [{"fact": "unit", "at": "description", "quote": "in seconds"}]
        self.assertEqual(evaluate(relies_on=good)[1], [])
        bad = [{"fact": "unit", "at": "description", "quote": "in milliseconds"}]
        self.assertIn("does not contain that quote", evaluate(relies_on=bad)[1][0])
        self.assertIn("it is open", evaluate(relies_on=[{"fact": "unit", "status": "open"}])[1][0])

    def test_content_the_repository_does_not_hold_is_not_review_evidence(self):
        for diff, mode in (("@@ -1 +1 @@\n-Subproject commit " + "a" * 40 + "\n+Subproject commit " + "b" * 40 + "\n", "160000"),
                           ("@@ -0,0 +1 @@\n+target\n", "120000"),
                           ("@@ -0,0 +1 @@\n+$ANSIBLE_VAULT;1.1;AES256\n", "100644")):
            self.assertTrue(snapshot.opaque({"b_mode": mode}, diff), diff)
        self.assertEqual(snapshot.opaque({"b_mode": "100644"}, "@@ -1 +1 @@\n-a\n+b\n"), "")

    def test_published_words_cannot_say_more_than_the_result(self):
        held = {"ready_to_merge": False}
        for text in ("This is ready to merge.", "LGTM", "I approved this change."):
            self.assertTrue(publish.contradiction(text, held), text)
        for text in ("This is not ready to merge.", "Merge the producer before this can be merged.",
                     "The approved list is read from config."):
            self.assertEqual(publish.contradiction(text, held), "", text)
        self.assertEqual(publish.contradiction("Ready to merge.", {"ready_to_merge": True}), "")


class Cited(Base):
    def test_a_dot_folder_keeps_its_dot(self):
        fake = DocFake("Per ./.github/spec.md the fee changes.")
        fake.raw[(".github/spec.md", HEAD)] = DOC.encode()
        self.take(fake)
        sources.collect(self.out, fake)
        self.assertEqual([s["path"] for s in sources.load(self.out)], [".github/spec.md"])

    def test_a_legacy_blob_link_without_the_dash_is_followed(self):
        fake = DocFake("Implements https://gitlab.test/group/app/blob/main/docs/spec.md")
        fake.raw[("docs/spec.md", HEAD)] = DOC.encode()
        fake.raw[("docs/spec.md", "main")] = DOC.encode()
        self.take(fake)
        sources.collect(self.out, fake)
        self.assertEqual([s["path"] for s in sources.load(self.out)], ["docs/spec.md"])
        self.assertEqual([s["path"] for s in sources._stored(self.out, "watch")], ["docs/spec.md"])

    def test_a_link_to_a_document_elsewhere_is_said_not_to_be_watched(self):
        fake = DocFake("See https://gitlab.test/other/app/-/blob/main/docs/spec.md")
        self.take(fake)
        sources.collect(self.out, fake)
        self.assertEqual(sources.load(self.out), [])
        self.assertIn("not read or watched by this script: https://gitlab.test/other/app/-/blob/main/docs/spec.md",
                      "\n".join(snapshot.index(self.out)))


class NearbyRepositories(unittest.TestCase):
    def test_nested_ignored_and_sibling_repositories_are_listed_by_path_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "app"
            for folder in (root, root / "ignored" / "lib", Path(temp) / "shared"):
                folder.mkdir(parents=True)
                subprocess.run(["git", "init", "-q", str(folder)], check=True, capture_output=True)
            (root / "plain").mkdir()
            (Path(temp) / "notes").mkdir()
            (root / ".gitignore").write_text("ignored/\n", encoding="utf-8")
            (root / "ignored" / "lib" / "secret.txt").write_text("never read", encoding="utf-8")
            out = Path(temp) / "snap"
            out.mkdir()
            snapshot.record_repositories(out, str(root / "plain"))
            found = snapshot.record_file(out / "repositories.json")
            self.assertEqual((found["paths"], found["complete"]), (["ignored/lib", "../shared"], True))
            line = snapshot.repositories_item(out)
            self.assertIn("ignored/lib, ../shared", line)
            self.assertIn("searched_in", line)
            self.assertNotIn("secret", line)
            snapshot.record_repositories(out, str(Path(temp) / "notes"))  # not a checkout: nothing to claim
            self.assertEqual(snapshot.repositories_item(out), "")


if __name__ == "__main__":
    unittest.main()
