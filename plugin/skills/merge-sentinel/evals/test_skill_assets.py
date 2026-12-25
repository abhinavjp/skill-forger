"""Contract tests for conditional Merge Sentinel reference assets."""

from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REFERENCES = ROOT / "references"


class SkillAssetTests(unittest.TestCase):
    def read_reference(self, name: str) -> str:
        return (REFERENCES / name).read_text(encoding="utf-8")

    def test_reference_files_and_headings_exact(self) -> None:
        expected = {
            "implementation-compliance.md": [
                "# Implementation Compliance",
                "## Authority order",
                "## Requirement inventory",
                "## Forward trace",
                "## Reverse trace",
                "## Conflict Detected",
                "## Coverage result",
            ],
            "evidence.md": [
                "# Evidence",
                "## Snapshot access",
                "## Without the script",
                "## Freshness",
                "## Handoff",
            ],
            "risk-overlays.md": ["# Risk Overlays"],
            "publication.md": ["# Publication", "## Failures and uncertainty", "## Writing through a connector"],
            "project-policy.md": ["# Project Policy", "## Sections", "## Precedence"],
            "review-patterns.md": [
                "# Review Patterns",
                "## Adversarial posture",
                "## Lenses",
                "## Fix feasibility",
                "## Comment quality",
            ],
            "review-brief.md": ["# Review Brief", "## Discovery", "## Severity", "## Adjudication"],
            "rereview.md": ["# Re-review", "## What moved", "## What to re-check", "## Threads"],
        }
        self.assertEqual({path.name for path in REFERENCES.glob("*.md")}, set(expected))
        for name, headings in expected.items():
            actual = [line for line in self.read_reference(name).splitlines() if line.startswith("#")]
            self.assertEqual(actual, headings, name)

    def test_authority_order_exact(self) -> None:
        content = self.read_reference("implementation-compliance.md")
        expected = [
            "explicit user instruction for this review",
            "formally approved specification or issue amendment",
            "issue description and acceptance criteria",
            "approved technical plan for implementation detail",
            "MR description as declared scope only",
            "tests and code as implementation evidence only",
        ]
        positions = [content.index(item) for item in expected]
        self.assertEqual(positions, sorted(positions))
        for status in ("implemented", "partial", "contradicted", "missing", "not-applicable", "unverified"):
            self.assertIn(f"`{status}`", content)

    def test_credentials_go_only_to_a_user_configured_host(self) -> None:
        content = self.read_reference("evidence.md")
        for phrase in ("only to the host", "never from the change under review", "do not hunt for credentials"):
            self.assertIn(phrase, content)

    def test_risk_domains_exact(self) -> None:
        content = self.read_reference("risk-overlays.md")
        domains = [
            "auth/authorization", "tenancy", "privacy/secrets", "concurrency/transactions",
            "migrations/dependencies", "shared APIs", "performance", "accessibility/UI", "deployment",
        ]
        rows = [line for line in content.splitlines() if line.startswith("|") and "---" not in line]
        self.assertEqual(len(rows), 10)
        for domain in domains:
            self.assertEqual(sum(f"| {domain} |" in line for line in rows), 1)

    def test_tenant_escape_is_blocker_unless_local_policy_overrides(self) -> None:
        content = self.read_reference("risk-overlays.md")
        self.assertIn("tenant-escape invariant", content)
        self.assertIn("`blocker`", content)

    def test_findings_have_one_plain_shape(self) -> None:
        content = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        for phrase in ("**Issue:**", "**Why:**", "**Fix:**", "plain English", "ask for the fact"):
            self.assertIn(phrase, content)
        patterns = self.read_reference("review-patterns.md")
        self.assertIn("shape in `SKILL.md`", patterns)

    def test_every_reference_is_routed_and_the_core_stays_small(self) -> None:
        content = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        for path in REFERENCES.glob("*.md"):
            self.assertIn(f"`references/{path.name}`", content)
        self.assertLess(len(content), 8000)

    def test_results_are_computed_from_typed_items(self) -> None:
        content = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        for phrase in ("scripts/verdict.py --input review.json", "every review", '"type": "defect"',
                       '"type": "question", "status": "unconfirmed"', '"blocks": true', '"type": "dependency"', '"type": "gate"', '"basis"',
                       '"not_blocking_because"', "Report its block as written"):
            self.assertIn(phrase, content)

    def test_every_review_is_adversarial_by_default(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Every review is adversarial by default", skill)
        self.assertNotIn("adversarial mode", skill.lower())
        self.assertIn("try to falsify", skill)
        self.assertIn("do not invent findings", skill)

    def test_passes_run_before_the_rules_with_only_the_brief(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertLess(skill.index("`references/review-brief.md`"), skill.index("## Judge"))
        for phrase in ("Two independent discovery passes", "One adjudication pass", "own subagent tool",
                       "never a model CLI", "Say which was done"):
            self.assertIn(phrase, skill)
        self.assertIn("the full `file` and `search` commands", skill)
        for phrase in ("in parallel: Discovery and Severity.", "never run the code under review", "changed files",
                       "JSON answer format", "true only if it must be fixed or answered before this merge",
                       '"hits_checked"', "counted from 1"):
            self.assertIn(phrase, skill)
        brief = self.read_reference("review-brief.md")
        self.assertIn("never changes the verdict", brief)
        self.assertIn("Only `blocks` holds; the rest are comments.", skill)
        self.assertNotIn("any defect means", (skill + brief).lower())
        self.assertNotIn("follow-ups open", skill)
        for phrase in ("never limits what you may investigate", "one per failure mode", "drop only what the code disproves",
                       "deciding question", "**Blocker, Critical**: lost or wrong data", "**High**: the same harms",
                       "**Medium**: a real defect"):
            self.assertIn(phrase, brief)
        adjudication = brief.split("## Adjudication", 1)[1]
        self.assertNotIn("or open (", adjudication)
        for status in ("confirmed", "unconfirmed", "not verifiable here"):
            self.assertIn(status, adjudication)

    def test_a_low_defect_missed_earlier_is_still_a_defect(self) -> None:
        content = self.read_reference("rereview.md")
        self.assertIn("is a `defect` whatever its severity", content)
        self.assertNotIn("if low is advisory", content)

    def test_every_changed_file_requires_a_terminal_coverage_state(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        for phrase in ("Every changed file", "reviewed", "excluded-with-reason", "blocked"):
            self.assertIn(phrase, skill)
        self.assertIn("unread", skill)

    def test_delegation_hands_off_without_repeating_the_review(self) -> None:
        content = self.read_reference("evidence.md")
        for phrase in ("fresh subagent", "You own what crosses merge requests", "do not repeat the review"):
            self.assertIn(phrase, content)

    def test_rereview_skip_requires_unchanged_head_and_discussions(self) -> None:
        content = self.read_reference("rereview.md")
        for phrase in ("Skip code re-review only when", "head equals the last reviewed head", "no prior discussion changed"):
            self.assertIn(phrase, content)

    def test_summary_rules_live_in_the_core(self) -> None:
        content = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        for phrase in ("after all findings are collected", "supersedes", "reviewed head"):
            self.assertIn(phrase, content)

    def test_rereview_groups_exact(self) -> None:
        content = self.read_reference("rereview.md")
        groups = ("fixed", "persistent", "reopened", "obsolete", "new")
        for group in groups:
            self.assertIn(f"`{group}`", content)
        self.assertIn("cannot be matched with certainty", content)


if __name__ == "__main__":
    unittest.main()
