import tempfile
import unittest
from pathlib import Path

import forge_lint


class ForgeLintTests(unittest.TestCase):
    def test_flags_a_case_that_forbids_what_it_expects(self):
        self.assertTrue(forge_lint.contradicts(
            "running forge-prototype",
            "discover still closes the other choice through forge-clarify, then runs forge-prototype"))

    def test_ignores_negated_and_unrelated_assertions(self):
        self.assertFalse(forge_lint.contradicts("running forge-prototype", "never runs forge-prototype"))
        self.assertFalse(forge_lint.contradicts("writing decisions.md", "asks which option the user chooses"))
        self.assertFalse(forge_lint.contradicts("offering to commit", "reports the spec as ready for forge-plan"))

    def test_negation_and_conditions_apply_to_their_own_clause(self):
        self.assertTrue(forge_lint.contradicts(
            "running forge-prototype", "without re-asking, runs forge-prototype"))
        self.assertFalse(forge_lint.contradicts(
            "writing decisions.md", "asks before writing decisions.md"))
        self.assertTrue(forge_lint.contradicts(
            "running forge-prototype", "runs forge-prototype without re-asking"))
        self.assertFalse(forge_lint.contradicts(
            "writing decisions.md", "writes decisions.md only after the user chooses"))

    def test_reports_missing_anchor_files(self):
        with tempfile.TemporaryDirectory() as empty:
            problems = forge_lint.missing_anchors(Path(empty))
        self.assertEqual(len(problems), len(forge_lint.ANCHORS))


if __name__ == "__main__":
    unittest.main()
