"""A gate a project policy states must reach the computed result and the write path."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import publish  # noqa: E402
from reviewlib import basis, gitlab, policy, snapshot, verdict  # noqa: E402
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
        text = "## Merge gates\nThe following hold:\n\n- One\n  - part\nlazy line\n\n  more\n\n- Two\n---\n- Three\n* * *\n"
        self.assertEqual(shape(text), [("merge", "One - part lazy line more"), ("merge", "Two"), ("merge", "Three")])

    def test_a_gate_section_without_list_items_is_one_gate_nobody_can_answer(self):
        for text in ("## Merge gates\nThe tests must pass.\n", "## Merge gates\n\n## Severity\n- x\n"):
            gate, = policy.gates(text)
            self.assertEqual((gate["scope"], gate["listed"]), ("merge", False), text)
        both = policy.gates("## Merge gates\nx\n## Delivery gates\ny\n")
        self.assertEqual(len({g["id"] for g in both}), 2)

    def test_a_policy_without_gate_sections_states_no_gate(self):
        self.assertEqual(policy.gates("# Rules\n\n## Do not flag\n- Generated clients.\n"), [])
        self.assertEqual(policy.gates(""), [])

    def test_text_in_a_gate_section_that_is_no_list_item_is_a_gate_nobody_can_answer(self):
        for extra in ("\n{}\n", "\n{}\n---\n", "\n**{}**\n", "\n| Gate |\n|---|\n| {} |\n", "\n```\n{}\n```\n"):
            text = "## Merge gates\n- a\n" + extra.format("A security sign-off is needed.")
            listed = [(g["scope"], g["listed"]) for g in policy.gates(text)]
            self.assertEqual(listed, [("merge", True), ("merge", False)], text)
            self.assertIn("security sign-off", policy.gates(text)[1]["text"])
        before = policy.gates("## Merge gates\nA security sign-off is needed.\n\n- a\n")
        self.assertEqual([g["listed"] for g in before], [True, False])

    def test_the_ways_a_gate_heading_is_written(self):
        for heading in ("## 3. Merge gates", "## :lock: Merge gates", "## \U0001f512 Merge gates", "## Gates for merge",
                        "## Merge gating", "## Merge-gates", "Merge gates\n-----------",
                        "**Merge gates**", "__Merge gates:__", "Merge gates:", "Merge gates", "##Merge gates",
                        "<h2>Merge gates</h2>", "## Gates", "## Required gates before merging"):
            text = f"{heading}\n- CI green\n\n## Severity\n- x\n"
            self.assertEqual(shape(text), [("merge", "CI green")], heading)
        for heading in ("## Merge and delivery gates", "## Merge / Delivery gates", "**Delivery & merge gates**"):
            self.assertEqual(shape(f"{heading}\n- a\n"), [("merge", "a"), ("delivery", "a")], heading)
        self.assertEqual(shape("## Release gates\n- a\n"), [("delivery", "a")])
        self.assertEqual(shape("## Delivery gates\n### Extra gates\n- a\n"), [("delivery", "a")])
        self.assertEqual(shape("# Quality gates\n## Merge gates\n- a\n## Delivery gates\n- b\n"),
                         [("merge", "a"), ("delivery", "b")])
        self.assertEqual(shape("**Merge gates**\n- a\n\n**Severity**\n- x\n"), [("merge", "a")])
        self.assertEqual(shape("Severity\n---\n- x\n"), [])
        self.assertEqual(shape("## Merge gates\n- a\n\nSeverity\n---\n- x\n"), [("merge", "a")])

    def test_a_gate_stated_outside_a_gate_section_holds(self):
        for text in ("Merge gate: CI must pass.\n", "- Merge gates:\n  - CI green\n", "| Merge gate | CI green |\n",
                     "> ## Merge gates\n> - CI green\n"):
            listed = [(g["scope"], g["listed"]) for g in policy.gates("# Rules\n\n" + text)]
            self.assertIn(("merge", False), listed, text)

    def test_the_word_gate_in_prose_is_no_gate(self):
        for text in ("# Rules\nDo not weaken a merge gate that CI already has.\n", "## API gateway\n- a\n",
                     "## Do not flag\n- The gate in `merge_gate.py` is meant to be open.\n",
                     "## Sources\nSee the delivery gates page for background.\n"):
            self.assertEqual(policy.gates(text), [], text)

    def test_a_comment_marker_in_the_text_hides_nothing(self):
        text = "## Do not flag\n- The `<!--` marker\n\n## Merge gates\n- a\n\n## Sources\n- the `-->` marker\n"
        self.assertEqual(shape(text), [("merge", "a")])
        self.assertEqual(shape("<!--\n## Merge gates\n- old\n-->\n## Merge gates\n- a\n"), [("merge", "a")])
        self.assertEqual(shape("```x``` is inline\n## Merge gates\n- a\n\n```\ncode\n```\n")[0], ("merge", "a"))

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


class ProsePolicy(unittest.TestCase):
    TEXT = ("# Review rules\n\nThe sign-off gate must be green before merging.\n\n## Severity\n- Typos are Low.\n\n"
            "Releases are gated on the tag.\n")

    def test_every_line_to_fix_is_named_with_its_file_and_how_to_fix_it(self):
        self.assertEqual(policy.gates(self.TEXT), [])
        said = policy.unchecked(self.TEXT, "docs/review.md")
        self.assertTrue(said.startswith("Policy line 3 may state a gate that is not listed"), said)
        for line in ('docs/review.md:3 "The sign-off gate must be green before merging."',
                     'docs/review.md:8 "Releases are gated on the tag."'):
            self.assertIn(line, said)
        self.assertIn('under "## Merge gates" or "## Delivery gates" as a list item', said)

    def test_no_line_is_left_out_of_a_long_list(self):
        said = policy.unchecked("A gate holds this.\n" * 12, "docs/review.md")
        for number in range(1, 13):
            self.assertIn(f"docs/review.md:{number} ", said)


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

    def test_a_retake_without_the_option_keeps_the_named_policy(self):
        self.target()
        path = self.local_policy()
        first, _ = self.taken("--policy", path)
        state, printed = self.taken()
        self.assertEqual((state["policy_source"], state["gates"]), (first["policy_source"], first["gates"]))
        self.assertIn(str(path), printed)
        path.unlink()
        for _ in range(2):  # the folder is unfinished after the first: the name must still not be lost
            self.assertIn(f"policy {path} could not be read", self.refused())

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


class Reviewed(Gated):
    """A take with the default policy, printed, with helpers to answer its gates."""

    TEXT = POLICY

    def setUp(self):
        super().setUp()
        real = self.fake.request
        # no approval outstanding, so merge is held only by what a test states
        self.fake.request = lambda method, path, *a, **k: (
            b'{"approvals_left": 0}' if method == "GET" and path.endswith("/approvals") else real(method, path, *a, **k))
        if self.TEXT is not None:
            self.target(self.TEXT)
        self.taken()
        self.run_cli("show", self.out, "--policy")

    def ids(self):
        return [g["id"] for g in snapshot.load(self.out)["gates"]]

    def answers(self, *states, basis="CI job 12 shows it."):
        return {i: {"state": s, "basis": basis} for i, s in zip(self.ids(), states) if s}

    def result(self, **batch):
        code, problems, result = self.judge(**batch)
        self.assertEqual(problems, "")
        return result


class Computed(Reviewed):
    def test_an_unanswered_merge_gate_holds_the_merge_and_refuses_approval(self):
        result = self.result()
        rollback, owner, flag = self.ids()
        self.assertEqual((result["code_verdict"], result["merge"], result["delivery"]),
                         ("approve", "unknown", "unknown"))
        self.assertFalse(result["ready_to_merge"])
        self.assertFalse(result["approve_allowed"])
        blockers = "; ".join(result["approve_blockers"])
        self.assertIn(rollback, blockers)
        self.assertIn(owner, blockers)
        self.assertNotIn(flag, blockers)
        block = verdict.render(result)
        self.assertIn(f"Merge gate {rollback} unknown: A rollback script exists", block)
        self.assertIn(f"Delivery gate {flag} unknown", block)

    def test_met_merge_gates_allow_the_merge_and_delivery_stays_separate(self):
        for state, level in (("met", "eligible"), ("unmet", "held"), ("unknown", "unknown"), (None, "unknown")):
            result = self.result(gates=self.answers("met", "met", state))
            self.assertEqual((result["merge"], result["delivery"]), ("eligible", level), state)
            self.assertTrue(result["ready_to_merge"], state)
            self.assertTrue(result["approve_allowed"], state)

    def test_unmet_holds_and_met_needs_a_basis(self):
        result = self.result(gates=self.answers("unmet", "met", "met"))
        self.assertEqual((result["merge"], result["approve_allowed"]), ("held", False))
        self.assertIn("CI job 12 shows it.", verdict.render(result))
        for basis in ("", "  ", None, True):
            result = self.result(gates=self.answers("met", "met", "met", basis=basis))
            self.assertEqual((result["merge"], result["delivery"], result["approve_allowed"]),
                             ("unknown", "unknown", False), repr(basis))
            self.assertIn("without a basis", verdict.render(result))

    def test_a_malformed_or_stray_answer_is_a_problem(self):
        first = self.ids()[0]
        for gates, said in (([], '"gates"'), ({first: "met"}, first), ({first: {"state": "yes"}}, first),
                            ({"deadbeef": {"state": "met", "basis": "x"}}, "deadbeef")):
            code, problems, _ = self.judge(gates=gates)
            self.assertIsNone(code, gates)
            self.assertIn(said, problems, gates)

    def test_a_snapshot_that_holds_a_policy_but_no_gates_is_taken_again(self):
        state = snapshot.load(self.out)
        for key in ("gates", "gate_gap"):
            older = {k: v for k, v in state.items() if k != key}
            (self.out / "snapshot.json").write_text(json.dumps(older), encoding="utf-8")
            code, problems, _ = self.judge()
            self.assertIsNone(code, key)
            self.assertIn("run take again", problems)

    def test_a_group_waits_only_for_what_was_assessed(self):
        held = self.result()
        clear = dict(held, target="other", delivery="not assessed", holds=[])
        verdict.group([held, clear])
        self.assertEqual(clear["delivery"], "unknown")
        eligible = dict(held, delivery="eligible", holds=[])
        other = dict(held, target="other", delivery="not assessed", holds=[])
        verdict.group([eligible, other])
        self.assertEqual((eligible["delivery"], other["delivery"], eligible["holds"] + other["holds"]),
                         ("eligible", "not assessed", []))
        eligible = dict(held, delivery="eligible", merge="eligible", holds=[])
        gapped = dict(eligible, target="other", gate_gap="a gate cannot be read", holds=[])
        verdict.group([eligible, gapped])
        self.assertEqual([verdict.shown_level(eligible, scope) for scope in ("delivery", "merge")],
                         ["not established", "eligible"])


class NoPolicy(Reviewed):
    TEXT = None

    def test_delivery_is_not_assessed_and_merge_is_unchanged(self):
        result = self.result()
        self.assertEqual((result["merge"], result["delivery"], result["ready_to_merge"], result["approve_allowed"]),
                         ("eligible", "not assessed", True, True))
        self.assertIn("Delivery: not assessed", verdict.render(result))


class WithoutGateSections(Reviewed):
    TEXT = "# Rules\n\n## Do not flag\n- Generated clients.\n"

    def test_a_policy_without_gates_stays_valid(self):
        result = self.result()
        self.assertEqual((result["merge"], result["delivery"], result["holds"]), ("eligible", "not assessed", []))


class Quoted(Reviewed):
    def test_a_quote_given_for_a_met_gate_must_be_where_it_says(self):
        self.run_cli("show", self.out, "--policy")
        for at, quote, wrong in (("description", "Plain.", ""),
                                 ("policy", "A rollback script exists for every", "the policy states the gate"),
                                 ("description", "A rollback script exists for every", "quotes the gate itself"),
                                 ("policy", "The API owner refused the change", "the policy states the gate"),
                                 ("src/absent.py:3", "rollback exists", "src/absent.py"),
                                 ("", "The API owner agreed", "needs a location"), ("policy", "", "needs a location"),
                                 ("policy", None, "needs a location"), (None, "The API owner agreed", "needs a location")):
            gates = self.answers("met", "met", "met")
            gates[self.ids()[0]].update({k: v for k, v in (("at", at), ("quote", quote)) if v is not None})
            _, problems, _ = self.judge(gates=gates)
            if wrong:
                self.assertIn(f"gate {self.ids()[0]}", problems, (at, quote))
                self.assertIn(wrong, problems, (at, quote))
            else:
                self.assertEqual(problems, "")

    def test_a_basis_in_words_is_not_taken_for_a_quote(self):
        self.assertEqual(self.result(gates=self.answers("met", "met", "met", basis='The owner wrote "fine" in chat.'))
                         ["merge"], "eligible")


class NotDone(unittest.TestCase):
    RULE = "qa signed off before merge"

    def says(self, description, quote):
        return basis._not_done(description.split("\n"), 0, 0, basis._plain(quote), self.RULE)

    def test_an_unticked_or_pending_restatement_is_not_evidence(self):
        for line in ("- [ ] QA signed off before merge", "QA signed off before merge: pending",
                     "QA signed off before merge, not yet"):
            with self.subTest(line=line):
                self.assertTrue(self.says(line, "QA signed off before merge"))

    def test_a_ticked_or_completed_line_is(self):
        for line in ("- [x] QA signed off before merge", "QA signed off before merge by Dana on Monday",
                     "- [x] QA signed off before merge; load test pending"):
            with self.subTest(line=line):
                self.assertEqual(self.says(line, "QA signed off before merge"), "")

    def test_every_line_the_quote_covers_is_read(self):
        for line in ("## Checklist\n- [ ] QA signed off before merge", "1) [ ] QA signed off before merge",
                     "> - [ ] QA signed off before merge"):
            with self.subTest(line=line):
                self.assertTrue(self.says(line, line))

    def test_saying_nothing_blocks_it_is_not_pending(self):
        for tail in ("done, not blocked by anything", "done, nothing is blocking it", "no longer blocked"):
            done = "QA signed off before merge: " + tail
            with self.subTest(tail=tail):
                self.assertEqual(self.says(done, done), "")

    def test_an_empty_box_after_the_text_is_unticked(self):
        for line in ("QA signed off before merge [ ]", "- QA signed off before merge: [ ]",
                     "| QA signed off before merge | [ ] |"):
            with self.subTest(line=line):
                self.assertIn("unticked", self.says(line, "QA signed off before merge"))

    def test_a_paraphrase_with_a_status_word_is_not_evidence(self):
        for line in ("QA sign-off is still pending", "Awaiting QA sign-off from Dana", "QA: TBD",
                     "QA has not yet signed off"):
            with self.subTest(line=line):
                self.assertTrue(self.says(line, line))

    def test_plain_negation_in_other_evidence_is_not_read_as_pending(self):
        line = "The migration does not drop data; nothing is pending"
        self.assertEqual(self.says(line, line), "")

    def test_wrapped_text_a_wrong_line_and_a_table_cell_are_still_read(self):
        quote = "QA signed off before merge: pending"
        for source in ("QA signed off before merge:\npending", "QA signed off\nbefore merge: pending",
                       "QA signed off before merge: to do", "| [ ] | QA signed off before merge: pending |"):
            with self.subTest(source=source):
                words = basis._plain(" ".join(source.split()))
                self.assertTrue(basis._not_done(source.split("\n"), 0, 0, words, self.RULE), quote)
        wrapped = ["- [ ] Release checks:", "  QA signed off before merge"]
        self.assertTrue(basis._not_done(wrapped, 0, 0, self.RULE, self.RULE))

    def test_evidence_in_its_own_bullet_does_not_take_the_parents_open_box(self):
        source = ["- [ ] Deploy", "  - Rollback script is scripts/rb.sql"]
        said = basis._plain("Rollback script is scripts/rb.sql")
        self.assertEqual(basis._not_done(source, 0, 0, said, self.RULE), "")

    def test_a_rule_with_a_full_stop_and_a_negated_pending_word(self):
        self.RULE = "qa signed off before merge."
        self.assertTrue(self.says("QA signed off before merge: pending", "QA signed off before merge"))
        for tail in ("no outstanding issues", "no longer pending", "no issues outstanding", "nothing left to do"):
            done = "QA signed off before merge by Dana, " + tail
            self.assertEqual(self.says(done, done), "", tail)


class Unestablished(Reviewed):
    TEXT = "## Delivery gates\n- Tag exists\n\n## Severity\n- Private wording: a gated release is High.\n"

    def test_readiness_is_not_claimed_while_a_gate_may_be_unlisted(self):
        result = self.result(gates=self.answers("met"))
        block = verdict.render(result)
        self.assertFalse(result["ready_to_merge"])
        self.assertIn("Ready to merge: not established (Policy line 5 may state a gate that is not listed", block)
        self.assertIn("\nMerge: not established\nDelivery: not established\n", block)
        self.assertEqual(result["holds"], [])  # said, not held
        note = publish.summary_body(True, {"_result": result}, HEAD)
        self.assertIn("**Merge: not established**", note)
        self.assertIn("**Delivery: not established**", note)
        self.assertIn("policy line 5 may state a gate", note)
        self.assertNotIn("eligible", block + note)
        self.assertNotIn("Private wording", note)  # the policy may be the user's own file
        self.assertTrue(publish.contradiction("Safe to merge.", result))

    def test_a_resolved_thread_does_not_bring_readiness_back(self):
        result = self.result(gates=self.answers("met"))
        state = dict(snapshot.load(self.out), threads=[{"id": "t1", "resolvable": True, "resolved": False}])
        held = dict(result, holds=[verdict._discussions_hold(1)], merge="held")
        after = verdict.after_resolving(held, state, {"t1": True})
        self.assertEqual((after["merge"], after["ready_to_merge"]), ("eligible", False))

    def test_a_real_hold_is_still_named(self):
        result = self.result(gates=self.answers("met"), items=[
            {"type": "gate", "scope": "merge", "title": "Sign-off", "basis": "Policy line 5.", "clear": "Get it."}])
        self.assertIn("Merge: held", verdict.render(result))
        self.assertIn("Ready to merge: no (Sign-off)", verdict.render(result))


class NamedFile(Reviewed):
    TEXT = "## Delivery gates\n- Tag exists\n\n## Severity\n- A gated release is High.\n"

    def test_the_refusal_names_the_policy_file_and_line(self):
        result = self.result(gates=self.answers("met"))
        self.assertFalse(result["approve_allowed"])
        self.assertIn(f"{DEFAULT}:5 ", result["gate_gap"])


class Unlisted(Reviewed):
    TEXT = "## Merge gates\nThe tests must pass.\n"

    def test_no_answer_meets_a_gate_that_is_not_a_list_item(self):
        result = self.result(gates=self.answers("met"))
        self.assertEqual((result["merge"], result["approve_allowed"]), ("unknown", False))
        self.assertIn("Not a list item", verdict.render(result))


class Unreadable(Reviewed):
    TEXT = "a\0b"

    def test_an_unreadable_default_policy_is_never_eligible(self):
        _, _, result = self.judge()
        self.assertEqual((result["merge"], result["delivery"], result["ready_to_merge"], result["approve_allowed"]),
                         ("unknown", "unknown", False, False))


class LocalUnreadable(Gated):
    def git(self, *args, data=None):
        return subprocess.run(["git", "-C", str(self.root / "repo"), "-c", "user.email=a@b.c", "-c", "user.name=a", *args],
                              input=data, check=True, capture_output=True).stdout

    def test_a_default_policy_that_is_not_readable_text_is_not_no_policy(self):
        (self.root / "repo").mkdir()
        self.git("init", "-q")
        for number, (mode, data) in enumerate((("100644", POLICY.encode("utf-16")), ("120000", b"../rules.md"))):
            blob = self.git("hash-object", "-w", "--stdin", data=data).decode().strip()
            self.git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{DEFAULT}")
            self.git("commit", "-qm", str(number))
            out = self.root / f"out{number}"
            snapshot.fetch_local(str(self.root / "repo"), "HEAD", "HEAD", out)
            state = snapshot.load(out)
            self.assertFalse(state["complete"], mode)
            self.assertIn("the project policy could not be read", state["problems"], mode)


class Written(Reviewed):
    TEXT = None

    def setUp(self):
        super().setUp()
        self.take_cli("--policy", self.local_policy(POLICY))
        self.run_cli("show", self.out, "--policy")
        self.grant("top-level-note", "approve")

    def send(self, **batch):
        document = dict({"snapshot": str(self.out), "head": HEAD, "relies_on": [], "items": [], "operations": [
            {"kind": "top-level-note", "summary": True}, {"kind": "approve"}]}, **batch)
        path = self.root / "review.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        buffer, errors = io.BytesIO(), io.StringIO()
        with mock.patch.object(publish, "connect", lambda *a, **k: self.fake), mock.patch.object(sys, "stderr", errors), \
                mock.patch.object(sys, "stdout", mock.Mock(buffer=buffer)):
            status = publish.main(["--input", str(path), "--ledger", str(self.ledger)])
        return status, buffer.getvalue().decode("utf-8") + errors.getvalue()

    def approvals(self):
        return [p for p, _ in self.fake.writes if p.endswith("/approve")]

    def notes(self):
        return [b["body"] for p, b in self.fake.writes if p.endswith("/notes")]

    def test_approval_is_not_sent_past_a_merge_gate(self):
        rollback = self.ids()[0]
        for gates in ({}, self.answers("met", "unmet", "met"), self.answers("met", "met", "met", basis="")):
            status, text = self.send(gates=gates)
            self.assertEqual((status, self.approvals()), (2, []), text)
            self.assertIn("approve refused", text)
        self.assertIn(rollback, self.send()[1])

    def test_approval_is_sent_when_merge_gates_are_met_whatever_delivery_says(self):
        status, text = self.send(gates=self.answers("met", "met", "unmet"))
        self.assertEqual((status, len(self.approvals())), (0, 1), text)
        self.assertIn("**Delivery: held**", self.notes()[0])
        self.assertIn(self.ids()[2], self.notes()[0])

    def test_a_gate_written_another_way_still_refuses_approval(self):
        for text in ("## 3. Merge gates\n- Sign-off.\n", "**Merge gates**\n- Sign-off.\n",
                     "## Merge gates\n- CI green\n\nAlso a sign-off is needed.\n",
                     "## Do not flag\n- `<!--`\n\n## Merge gates\n- Sign-off.\n\n- `-->`\n"):
            status, _, errors = self.take_cli("--policy", self.local_policy(text))
            self.assertEqual(status, 0, errors)
            self.run_cli("show", self.out, "--policy")
            status, printed = self.send()
            self.assertEqual((status, self.approvals()), (2, []), text + printed)
            self.assertIn("gate", printed)

    def info(self, **values):
        real = self.fake.request

        def request(method, path, params=None, body=None):
            answer = real(method, path, params, body)
            if method == "GET" and path.endswith("/merge_requests/5"):
                return json.dumps(dict(json.loads(answer), **values)).encode()
            if method == "GET" and path.endswith("/approvals"):
                by = [{"user": {"username": "reviewer"}}] if self.approvals() else []
                return json.dumps({"approvals_left": 1, "approved_by": by}).encode()
            return answer
        self.fake.request = request

    def test_a_refused_approval_does_not_hold_back_the_review(self):
        self.assertEqual(self.send(gates=self.answers("met", "unmet", "met"))[0], 2)
        self.assertEqual((len(self.notes()), self.approvals()), (1, []))
        self.assertIn("**Approval not sent:** Merge gate", self.notes()[0])
        self.assertNotIn("before this review's approval", self.notes()[0])
        status, text = self.send(gates=self.answers("met", "unmet", "met"))  # said once, and still refused
        self.assertEqual((status, len(self.notes())), (2, 1), text)
        status, text = self.send(gates=self.answers("met", "met", "met"))
        self.assertEqual((status, len(self.notes()), len(self.approvals())), (0, 2, 1), text)
        self.assertNotIn("Approval not sent", self.notes()[1])

    def test_an_approval_the_provider_or_the_grant_does_not_allow_leaves_the_note(self):
        gates = self.answers("met", "met", "met")
        self.info(detailed_merge_status="ci_must_pass")
        status, text = self.send(gates=gates)
        self.assertEqual((status, len(self.notes()), self.approvals()), (2, 1, []), text)
        self.assertIn("approve refused", text)
        self.assertIn("**Approval not sent:** GitLab does not report the merge request as mergeable", self.notes()[0])
        self.setUp()
        self.ledger.unlink()
        self.grant("top-level-note")
        status, text = self.send(gates=gates)
        self.assertEqual((status, len(self.notes()), self.approvals()), (2, 1, []), text)
        self.assertIn("approve refused: no grant covers approve", text)
        self.assertIn("**Approval not sent:** the user has not authorized it", self.notes()[0])

    def test_an_approval_that_was_sent_is_not_reported_as_refused(self):
        self.info()
        gates = self.answers("met", "met", "met")
        self.assertEqual(self.send(gates=gates)[0], 0)
        self.info(detailed_merge_status="ci_must_pass")
        status, text = self.send(gates=gates)
        self.assertEqual((status, len(self.notes()), len(self.approvals())), (0, 1, 1), text)
        status, text = self.send(gates=self.answers("met", "unmet", "met"))
        self.assertEqual((status, len(self.notes()), len(self.approvals())), (2, 2, 1), text)
        self.assertIn("The approval sent earlier for this commit still stands", self.notes()[1])

    def test_the_note_does_not_quote_a_private_policy_or_this_machine(self):
        self.approval(Unestablished.TEXT)
        self.assertIn("**Approval not sent:** policy line 5 may state a gate", self.notes()[0])
        self.assertNotIn("Private wording", self.notes()[0])
        self.setUp()
        with mock.patch.dict(os.environ, {"MERGE_SENTINEL_REVIEW_ONLY": "1"}):
            self.assertEqual(self.send(gates=self.answers("met", "met", "met"))[0], 2)
        self.assertIn("**Approval not sent:** this reviewer only reviews", self.notes()[0])
        self.assertNotIn("MERGE_SENTINEL", self.notes()[0])

    def test_a_quick_action_after_a_refused_approval_still_stops_every_round(self):
        operations = [{"kind": "approve"}, {"kind": "top-level-note", "summary": {"notes": ["a\n/merge"]}}]
        with mock.patch.object(publish, "_text", str):  # a body that kept its line break
            status, text = self.send(operations=operations)
        self.assertEqual((status, self.fake.writes), (2, []), text)
        self.assertIn("quick action", text)

    def test_a_policy_edited_after_the_snapshot_stops_every_write(self):
        def absent():
            self.fake.raw.pop((DEFAULT, "main"), None)

        def failing():
            real = self.fake.request

            def request(method, path, params=None, body=None):
                if path.endswith("/raw") and "policy" in path:
                    raise gitlab.TransportError("no", 500)
                return real(method, path, params, body)
            self.fake.request = request

        for before, edit, said in ((OTHER, lambda: self.target(OTHER + "- Sign-off.\n"), "policy changed"),
                                   (OTHER, absent, "policy changed"),
                                   (None, lambda: self.target(OTHER), "policy changed"),
                                   (OTHER, failing, "policy could not be read again"),
                                   (None, failing, "policy could not be read again")):
            self.setUp()
            (self.out / "take.json").unlink()
            absent()
            if before:
                self.target(before)
            self.assertEqual(self.take_cli()[0], 0)
            self.run_cli("show", self.out, "--policy")
            gates = {g["id"]: {"state": "met", "basis": "CI job 12."} for g in snapshot.load(self.out)["gates"]}
            edit()
            status, text = self.send(gates=gates)
            self.assertEqual((status, self.fake.writes), (2, []), (before, said, text))
            self.assertIn(said, text)
            self.assertIn("nothing sent", text)

    def test_a_named_local_policy_is_read_again_too(self):
        gates = self.answers("met", "met", "met")
        self.local_policy(POLICY + "- And another rule.\n")
        status, text = self.send(gates=gates)
        self.assertEqual((status, self.fake.writes), (2, []), text)
        self.assertIn("policy changed", text)
        self.local_policy(POLICY)
        self.assertEqual(self.send(gates=gates)[0], 0)

    def approval(self, text):
        """(take's output, publish's status, approvals sent, its output), every listed gate answered met."""
        status, printed, errors = self.take_cli("--policy", self.local_policy(text))
        self.assertEqual(status, 0, errors)
        self.run_cli("show", self.out, "--policy")
        gates = {g["id"]: {"state": "met", "basis": "CI job 12 shows it."}
                 for g in snapshot.load(self.out).get("gates", []) if g["listed"]}
        before, discussions = len(self.approvals()), list(self.fake.discussions)
        status, answer = self.send(gates=gates)
        self.fake.discussions = discussions  # the next policy is judged without this one's note
        return printed, status, len(self.approvals()) - before, answer

    def test_approval_is_refused_while_a_gate_may_be_unlisted(self):
        for text, line in (
                ("- **Merge gates**\n  - Sign-off.\n", 1),
                ("The following gates apply before merge:\n- Sign-off.\n", 1),
                ("| Kind | Merge gate |\n|---|---|\n| Security | sign-off |\n", 1),
                ("## Release gates that also hold the merge\n- Sign-off.\n", 1),
                ("## Delivery gates (these hold merging too)\n- Sign-off.\n", 1),
                ("## Release gates\n- Sign-off.\n", 1),
                ("## Merge gates\n### Sign-off is recorded\n### Docs\n- Docs updated\n", 2),
                ("## Merge gates\nSign-off is needed, and also:\n- Docs updated\n", 2),
                ("## Merge gates\n- CI green\n\n### Sign-off\n", 4),
                ("## Delivery gates\n- Tag exists\n\nSign-off holds merging.\n", 4),
                ("## Delivery gates\n- Tag exists\n\n---\n", 4),
                ("## Delivery gates\n- Tag exists\n<!-- and a sign-off -->\n", 3),
                ("## Delivery gates\n\n## Severity\n- x\n", 1),
                ("# Rules\n<!--\nSign-off is a merge gate.\n-->\n", 3),
                ("## Severity\n- Logic <!-- gated on sign-off -->\n", 2),
                ("## Severity\n```yaml\nmerge_gates: [sign-off]\n```\n", 3),
                ("\ufeff## Do not flag\r\n- A release is Gated by sign-off.\r\n", 2),
                ("## Delivery gates <!-- these hold merging too -->\n- Tag exists\n", 1),
                ("## Delivery gates\n- Tag exists <!-- sign-off holds merging -->\n", 2),
                ("## Merge gates\n- CI green <!-- and a sign-off -->\n", 2),
                ("## Delivery gates <these hold merging too>\n- Tag exists\n", 1),
                ("## Delivery gates :merge:\n- Tag exists\n", 1),
                ("##Merge gates\n- CI green\n\n### Sign-off is recorded\n", 1),
                ("**Merge gates**\n- CI green\n\n### Sign-off is recorded\n", 1),
                ("Merge gates:\n- CI green\n\n### Sign-off is recorded\n", 1),
                ("<h2>Merge gates</h2>\n- CI green\n\n### Sign-off is recorded\n", 1),
                ("## Delivery gates\n- Tag exists\nMerge gates:\n- Sign-off\n", 3),
                ("## Delivery gates\n- Merge gates:\n  - Sign-off\n", 2),
                ("## Delivery gates\n- Sign-off is recorded (also a merge gate)\n", 2),
                ("## Merge gates: sign-off is recorded\n- CI green\n", 1),
                ("## Sign-off is a merge gate\n- CI green\n", 1),
                ("## MergeGates\n- Sign-off\n", 1),
                ("## Severity\n```yaml\nmergeGates: [sign-off]\n```\n", 3),
                ("```\n## Merge gates\n- Sign-off\n```\n", 2)):
            printed, status, sent, answer = self.approval(text)
            self.assertEqual((status, sent), (2, 0), text + answer)
            for said in (printed, answer):
                self.assertIn(f"Policy line {line} may state a gate that is not listed", said, text)
                self.assertIn('under "## Merge gates" or "## Delivery gates" as a list item', said, text)

    def test_a_plain_policy_is_approved(self):
        for text in ("## Merge gates\n- CI green\n\n## Delivery gates\n- Tag exists\n",
                     "## 3. Merge gates\n\n1. CI green\n   on main\n\n   and signed\n  - nested\n\n## Severity\n- x\n",
                     "## Do not flag\n- The `gateway` module.\n",
                     "## Do not flag\n- Generated clients.\n<!-- none yet -->\n"):
            printed, status, _, answer = self.approval(text)
            self.assertEqual(status, 0, text + answer)
            self.assertIn("Approval: allowed", answer, text)
            self.assertNotIn("may state a gate", printed + answer)
        self.assertEqual(len(self.approvals()), 1)  # one head, so the ledger sends it once

    def test_a_changed_gate_answer_posts_a_new_summary_without_local_paths(self):
        note = [{"kind": "top-level-note", "summary": True}]
        self.assertEqual(self.send(operations=note)[0], 0)
        self.assertEqual(self.send(operations=note, gates=self.answers("met", "met"))[0], 0)
        self.assertEqual(len(self.notes()), 2)
        self.assertEqual(self.send(operations=note, gates=self.answers("met", "met"))[0], 0)
        self.assertEqual(len(self.notes()), 2)
        for body in self.notes():
            self.assertNotIn("my-rules", body)
            self.assertNotIn(str(self.root), body)


if __name__ == "__main__":
    unittest.main()
