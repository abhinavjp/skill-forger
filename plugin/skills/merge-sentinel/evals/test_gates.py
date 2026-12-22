"""A gate a project policy states must reach the computed result and the write path."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from reviewlib import policy, snapshot  # noqa: E402
from test_evidence import Command  # noqa: E402
from test_snapshot import HEAD  # noqa: E402

POLICY = """# Rules

## Merge gates
- A rollback script exists for every migration.
- The API owner agreed to the change.

## Delivery gates
- The feature flag is off in production.

## Severity
- Naming is never more than Low.
"""


def shape(text):
    return [(g["scope"], g["text"]) for g in policy.gates(text)]


class Parser(unittest.TestCase):
    def test_each_list_item_under_a_gate_heading_is_one_gate(self):
        self.assertEqual(shape(POLICY), [("merge", "A rollback script exists for every migration."),
                                         ("merge", "The API owner agreed to the change."),
                                         ("delivery", "The feature flag is off in production.")])
        self.assertEqual(shape("## Merge gates\n* a\n+ b\n1. c\n2) d\n"), [("merge", x) for x in "abcd"])

    def test_the_id_ignores_how_the_item_is_spaced(self):
        first, = policy.gates("## Merge gates\n- Tests   pass\n  on main\n")
        second, = policy.gates("## Merge gates\n\n*  Tests pass on main\n")
        self.assertEqual(first["id"], second["id"])
        self.assertRegex(first["id"], r"^[0-9a-f]{8}$")
        self.assertNotEqual(first["id"], policy.gates("## Merge gates\n- Tests pass on the branch\n")[0]["id"])

    def test_wrapped_and_nested_lines_belong_to_their_item(self):
        text = "## Merge gates\nThe following hold:\n- One\n  - part\nlazy line\n\n  more\n\nA closing remark.\n- Two\n"
        self.assertEqual(shape(text), [("merge", "One - part lazy line more"), ("merge", "Two")])

    def test_a_gate_section_without_list_items_is_one_gate_nobody_can_answer(self):
        for text in ("## Merge gates\nThe tests must pass.\n", "## Merge gates\n\n## Severity\n- x\n"):
            gate, = policy.gates(text)
            self.assertEqual((gate["scope"], gate["listed"]), ("merge", False), text)
        both = policy.gates("## Merge gates\nx\n## Delivery gates\ny\n")
        self.assertEqual(len({g["id"] for g in both}), 2)

    def test_a_policy_without_gate_sections_states_no_gate(self):
        self.assertEqual(policy.gates("# Rules\n\n## Do not flag\n- Generated clients.\n"), [])
        self.assertEqual(policy.gates(""), [])

    def test_how_the_file_is_written_does_not_hide_a_gate(self):
        for text in ("\ufeff## Merge gates\r\n- a\r\n", "### **Merge Gates:**\n- a\n", "# Merge gate\n## Database\n- a\n",
                     "## Merge gates (required)\n- a\n", "  ## MERGE GATES ##\n  - a\n"):
            self.assertEqual(shape(text), [("merge", "a")], repr(text))

    def test_an_example_in_a_comment_or_fence_neither_adds_nor_ends_a_section(self):
        text = "## Merge gates\n<!-- - not a gate -->\n- a\n  ```sh\n# run this\n- flag\n  ```\n- b\n"
        self.assertEqual([t for _, t in shape(text)], ["a ```sh # run this - flag ```", "b"])
        self.assertEqual(shape("```\n## Merge gates\n- example\n```\n"), [])
        self.assertEqual(shape("```\n\n## Merge gates\n- a\n"), [("merge", "a")])  # an unclosed fence hides nothing


DEFAULT = ".merge-sentinel/policy.md"
OTHER = "## Merge gates\n- A load test ran.\n"


class Gated(Command):
    def target(self, text=POLICY, path=DEFAULT, ref="main"):
        self.fake.raw[(path, ref)] = text.encode("utf-8")

    def local_policy(self, text=OTHER, name="my-rules.md"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def taken(self, *extra):
        status, printed, errors = self.take_cli(*extra)
        self.assertEqual(status, 0, errors)
        return snapshot.load(self.out), printed

    def refused(self, *extra):
        status, _, errors = self.take_cli(*extra)
        self.assertEqual(status, 2, errors)
        return errors


class Source(Gated):
    def test_the_default_policy_is_the_target_branchs_never_the_heads(self):
        self.target()
        self.target(OTHER, ref=HEAD)
        state, printed = self.taken()
        self.assertEqual([g["text"] for g in state["gates"]], [t for _, t in shape(POLICY)])
        self.assertEqual((state["policy_source"]["from"], state["policy_source"]["path"]), ("target", DEFAULT))
        self.assertRegex(state["policy_source"]["hash"], r"^[0-9a-f]{16}$")
        trusted = printed.split("Everything below comes from the change")[0]
        for gate in state["gates"]:
            self.assertIn(f"{gate['scope']} {gate['id']}: {gate['text']}", trusted)

    def test_a_local_file_the_user_names_replaces_the_default(self):
        self.target()
        path = self.local_policy()
        state, printed = self.taken("--policy", path)
        self.assertEqual([g["text"] for g in state["gates"]], ["A load test ran."])
        self.assertEqual(state["policy_source"]["from"], "file")
        self.assertIn(str(path), printed)
        self.assertIn("A load test ran.", self.run_cli("show", self.out, "--policy")[1])

    def test_a_relative_path_is_read_from_the_target_branch_not_from_disk_or_head(self):
        self.target(OTHER, "docs/review.md")
        self.target(POLICY, "docs/review.md", HEAD)
        self.local_policy("## Merge gates\n- From disk.\n", "docs/review.md")
        before = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, before)
        state, _ = self.taken("--policy", "./docs/review.md")
        self.assertEqual([g["text"] for g in state["gates"]], ["A load test ran."])
        self.assertEqual((state["policy_source"]["from"], state["policy_source"]["path"]), ("target", "docs/review.md"))

    def test_a_named_policy_that_cannot_be_read_is_a_failure(self):
        self.target()
        self.target(OTHER, "new.md", HEAD)  # only the change has it
        for name in ("new.md", self.root / "absent.md", self.local_policy("", "empty.md"),
                     self.local_policy("a\0b", "binary.md")):
            errors = self.refused("--policy", name)
            self.assertIn("policy", errors, name)
            self.assertIn("--policy", errors, name)
            self.assertIn("--policy", snapshot.unfinished(self.out), name)
            verdict_, problems, _ = self.judge()
            self.assertIsNone(verdict_, name)
            self.assertIn("--policy", problems, name)

    def test_a_copy_of_a_file_the_change_edits_is_not_a_policy(self):
        self.fake.diffs[0].update(old_path=DEFAULT, new_path=DEFAULT)
        checkout = self.local_policy(OTHER, "checkout/" + DEFAULT)
        self.assertIn("change under review", self.refused("--policy", checkout))

    def test_a_retake_says_that_the_policy_changed(self):
        self.target()
        self.taken()
        self.assertNotIn("Policy changed", self.taken()[1])
        self.assertIn("Policy changed", self.taken("--policy", self.local_policy())[1])

    def test_the_policy_can_be_quoted_by_the_name_it_was_given(self):
        path = self.local_policy()
        self.taken("--policy", path)
        self.run_cli("show", self.out, "--policy")
        for at in ("policy", f"{path}:2"):
            _, problems, _ = self.judge(relies_on=[{"fact": "a test is required", "at": at, "quote": "A load test ran."}])
            self.assertEqual(problems, "", at)


class LocalSource(Gated):
    def git(self, *args):
        import subprocess
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
                       check=True, capture_output=True)

    def commit(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
        self.git("add", "-A")
        self.git("commit", "-qm", name)

    def setUp(self):
        super().setUp()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.commit(DEFAULT, POLICY)
        self.git("tag", "base")
        self.commit(DEFAULT, "## Merge gates\n- Anything goes.\n")

    def local(self, *extra):
        return self.run_cli("take", "--local", "--base", "base", "--head", "HEAD", "--repo", self.repo,
                            "--out", self.out, *extra)

    def texts(self):
        return [g["text"] for g in snapshot.load(self.out)["gates"]]

    def test_the_base_version_judges_the_change(self):
        for extra in ((), ("--policy", DEFAULT)):
            status, _, errors = self.local(*extra)
            self.assertEqual(status, 0, errors)
            self.assertEqual(self.texts(), [t for _, t in shape(POLICY)], extra)

    def test_the_changed_copy_in_the_checkout_cannot_be_named(self):
        status, _, errors = self.local("--policy", self.repo / DEFAULT)
        self.assertEqual(status, 2, errors)
        self.assertIn("change under review", errors)

    def test_a_file_outside_the_repository_is_used(self):
        status, _, errors = self.local("--policy", self.local_policy())
        self.assertEqual(status, 0, errors)
        self.assertEqual(self.texts(), ["A load test ran."])


if __name__ == "__main__":
    unittest.main()
