"""A gate a project policy states must reach the computed result and the write path."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from reviewlib import policy  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
