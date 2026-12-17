"""Findings are rendered by the script, raised once, and uses outside the diff are listed."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import publish
from reviewlib import usages, verdict
from reviewlib.models import ValidationError

FINDING = {"kind": "inline-discussion", "path": "src/a.py", "line": 3, "severity": "high",
           "title": "Retry never stops", "issue": "The loop has no limit.",
           "why": "A failing call runs forever.", "fix": "Stop after 3 tries."}


class RenderTests(unittest.TestCase):
    def test_finding_has_one_shape(self):
        self.assertEqual(
            publish.finding_body(FINDING),
            "**High: Retry never stops**\n\n**Issue:** The loop has no limit.\n\n"
            "**Why:** A failing call runs forever.\n\n**Fix:** Stop after 3 tries.")

    def test_a_finding_without_its_parts_is_refused(self):
        for broken in (dict(FINDING, why=" "), dict(FINDING, severity="bad"), {"body": "prose"}):
            with self.assertRaises(ValidationError):
                publish.finding_body(broken)

    def test_summary_is_built_from_the_computed_result(self):
        state = {"mode": "gitlab", "project": "g/p", "iid": "1", "refs": {"head_sha": "a" * 40},
                 "mr": {"state": "opened"}, "pipeline": {"status": "failed"}, "jobs": [{"name": "test", "status": "failed"}],
                 "files": [{}], "problems": []}
        defect = dict(FINDING, type="defect")
        batch = {"items": [defect], "unread": ["big.sql: too large"]}
        batch["_result"] = verdict.decide(state, batch, {"deps": {}, "search": {}, "seen": {}})
        text = publish.summary_body(True, batch, "abcdef1234567890")
        self.assertIn("**Code review: do not approve** (head abcdef12)", text)
        self.assertIn("- High: Retry never stops (`src/a.py:3`)", text)
        self.assertIn("**Merge: held**", text)
        self.assertIn("- Pipeline failed. Why: Failed jobs: test. To clear: Fix the failing jobs", text)
        self.assertIn("**Not reviewed**\n- big.sql: too large", text)

    def test_summary_refuses_typed_holds_and_rounds_without_items(self):
        with self.assertRaises(ValidationError):
            publish.summary_body({"holds": [{"title": "x", "why": "y"}]}, {"code_verdict": "approve"}, "a" * 40)
        with self.assertRaises(ValidationError):
            publish.summary_body({"merge": "eligible"}, {"_result": {"code_verdict": "approve"}}, "a" * 40)

    def test_same_place_or_title_is_already_raised(self):
        request = {"body": publish.finding_body(FINDING),
                   "position": {"new_path": "src/a.py", "new_line": 3}}
        self.assertEqual(publish._already_raised(request, [("d1", "src/a.py", 4, "other words")]), "d1")
        self.assertEqual(publish._already_raised(request, [("d2", "src/a.py", 90, "retry never stops")]), "d2")
        self.assertEqual(publish._already_raised(request, [("d3", "src/a.py", 90, "unrelated")]), "")
        self.assertEqual(publish._already_raised(request, [("d4", "src/b.py", 3, "retry never stops")]), "")


class ReplyTests(unittest.TestCase):
    def test_a_reply_about_an_open_finding_has_the_same_shape(self):
        planned = publish.plan(Path("."), {"threads": [{"number": 1, "id": "d1"}], "project": "g/p", "iid": "1",
                                           "refs": {"head_sha": "a" * 40}},
                               {"operations": [dict(FINDING, kind="reply", thread="T1")]})
        self.assertTrue(planned[0]["body"].startswith("**High: Retry never stops**"))


class UsageNameTests(unittest.TestCase):
    def test_declared_and_enclosing_names(self):
        diff = ("@@ -1,4 +1,4 @@\n export function monthOf(iso) {\n-  return old(iso);\n+  return next(iso);\n }\n"
                "@@ -9 +9 @@\n-export const RETRY_LIMIT = 3;\n+export const RETRY_LIMIT = 5;\n"
                "@@ -20,3 +20,3 @@ def parse_amount(text):\n     total = 0\n-    return total\n+    return text\n")
        declared, enclosing = usages.changed_names(diff)
        self.assertEqual(declared, ["RETRY_LIMIT"])
        self.assertEqual(enclosing, ["monthOf", "parse_amount"])


if __name__ == "__main__":
    unittest.main()
