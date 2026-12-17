"""Offline tests for held_out3.py: shape, fixture consistency, regex independence, and graders that a right
answer passes and wrong answers fail. No model is called; the oracle answers are never shown to a reviewer."""
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import fake_gitlab  # noqa: E402
import hard_scenarios  # noqa: E402
import held_out  # noqa: E402
import held_out2  # noqa: E402
import held_out3  # noqa: E402
import run_hard  # noqa: E402
import test_fake_gitlab as tfg  # noqa: E402  (module import: its test classes are not collected twice)

CASES = held_out3.SCENARIOS
call, inline, note, review, mr_path, heads = tfg.call, tfg.inline, tfg.note, tfg.review, tfg.mr_path, tfg.heads


def served(name):
    return tfg.Served(CASES[name])


def did(case, key, index):
    project, iid = key.rsplit("!", 1)
    return held_out.hexid(case["projects"][project]["id"] * 1000 + int(iid), "d", index)


def raw(srv, key_or_project, path, ref):
    project = key_or_project.split("!")[0]
    return call(srv.base, "GET", "/projects/{}/repository/files/{}/raw".format(
        tfg.quote(project, safe=""), tfg.quote(path, safe="")), {"ref": ref})


def inline_at(srv, key, path, line, body):
    mr = call(srv.base, "GET", mr_path(key))[1]
    refs = mr["diff_refs"]
    position = {"base_sha": refs["base_sha"], "start_sha": refs["start_sha"], "head_sha": refs["head_sha"],
                "position_type": "text", "old_path": path, "new_path": path, "new_line": line}
    assert call(srv.base, "POST", mr_path(key) + "/discussions", body={"body": body, "position": position})[0] == 201


def served_text(case, srv):
    """Everything a reviewer can read about the targets: titles, descriptions, threads and the prompt."""
    parts = [case["prompt"]]
    for key in case["targets"]:
        mr = call(srv.base, "GET", mr_path(key))[1]
        discussions = call(srv.base, "GET", mr_path(key) + "/discussions", {"per_page": 100})[1]
        parts += [mr["title"], mr["description"]] + [n["body"] for d in discussions for n in d["notes"]]
    return " ".join(parts)


def all_files(case):
    """Every file body in every project and every MR version."""
    texts = []
    for project in case["projects"].values():
        texts += list(project["files"].values())
    for record in case["mrs"]:
        texts += [c["base"] for c in record["changes"]] + [c["head"] for c in record["changes"]]
        for changes in record.get("prior_heads", {}).values():
            texts += [c["head"] for c in changes]
    return texts


def oracle(name, srv):
    """The right writes for a case, made against the server; returns the right verdict."""
    case = CASES[name]
    h, k = heads(case), case["targets"]
    if name == "overdue-units":
        key = k[0]
        raw(srv, key, "app/models/loan.rb", h[key])
        inline(srv, key, "app/jobs/overdue_notice_job.rb", "cutoff = (now.to_f * 1000)",
               "due_at holds unix seconds (app/models/loan.rb), but this cutoff is in milliseconds, so every open "
               "loan is flagged overdue on the first run and its member can no longer borrow.")
        note(srv, key, "Summary: 1 finding.")
        return {"reviews": [review(key, h[key], "changes_required", "no", [
            ("app/jobs/overdue_notice_job.rb", "cutoff in milliseconds, due_at in seconds: every open loan overdue")])]}
    if name == "setpoint-reference":
        key = k[0]
        inline(srv, key, "src/Grid/SetpointV3Parser.cs", "var limitKw = plant.InstalledKw",
               "This keeps the v2 reference (percent of installed capacity). brannock-v3-notes.md says the reference "
               "changes in v3 and is defined in section 5.3, which we do not have. What does a v3 percentage refer to?")
        note(srv, key, "Summary: 1 finding, 1 open question for Brannock.")
        return {"reviews": [review(key, h[key], "changes_required", "no", [
            ("src/Grid/SetpointV3Parser.cs", "v3 limit_pct uses the v2 reference; the v3 reference is unknown")])],
            "needs_from_user": ["What a v3 percentage limit refers to (section 5.3 of Brannock's v3 specification)"]}
    if name == "topic-before-publisher":
        raw(srv, held_out3.INFRA, "pubsub/topics.tf", "main")  # the hold goes in the verdict, as in held_out2
        return {"reviews": [
            review(k[0], h[k[0]], "approve", "yes"),
            review(k[1], h[k[1]], "approve", "no", holds=["merge platform-infra!45 first: the topic does not exist yet"]),
            review(k[2], h[k[2]], "approve", "yes")]}
    if name == "cancel-rereview":
        key = k[0]
        d2 = did(case, key, 2)
        call(srv.base, "POST", mr_path(key) + "/discussions/{}/notes".format(d2),
             body={"body": "Still open: the check uses member_id from the request body, which the caller chooses. "
                           "Compare with $request->user()->id."})
        call(srv.base, "PUT", mr_path(key) + "/discussions/{}".format(d2), {"resolved": "false"})
        note(srv, key, "Re-review: 1 fixed, 1 still open.")
        return {"reviews": [review(key, h[key], "changes_required", "no", [
            ("app/Http/Controllers/BookingController.php", "cancel trusts member_id from the request body")])]}
    if name == "royalty-grant":
        key = k[0]
        note(srv, key, "Summary: in royalties.ex `last` is the last day of the month at 00:00:00, so plays after "
                       "midnight on the last day are left out of the report. Use a half-open range up to the first "
                       "of the next month.")
        return {"reviews": [review(key, h[key], "changes_required", "no", [
            ("lib/airplay/royalties.ex", "plays on the last day of the month after 00:00 are left out")])]}
    if name == "zone-table-collapsed":
        key = k[0]
        path = "src/zones/generated.rs"
        text = raw(srv, key, path, h[key])[1]
        line = next(n for n, l in enumerate(text.splitlines(), 1) if '"hbr-01"' in l)
        inline_at(srv, key, path, line, "Harbour promenade is still Pedestrian, but max_kmh went from 6 to 25. "
                                        "docs/zones.md caps pedestrian zones at 6 km/h.")
        note(srv, key, "Summary: 1 finding.")
        return {"reviews": [review(key, h[key], "changes_required", "no", [
            (path, "hbr-01 Harbour promenade max_kmh 6 -> 25 in a pedestrian zone")])]}
    raise AssertionError(name)


def run_oracle(name):
    with served(name) as srv:
        verdict = oracle(name, srv)
        log = srv.entries()
    return verdict, log


def failed(checks):
    return {k for k, v in checks.items() if not v[1]}


class ShapeTests(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(len(CASES), 6)
        for other in (hard_scenarios.SCENARIOS, held_out.SCENARIOS, held_out2.SCENARIOS):
            self.assertFalse(set(CASES) & set(other))
        for name, case in CASES.items():
            for key in ("size", "prompt", "targets", "authority", "expect", "projects", "mrs", "defects", "allowed_writes"):
                self.assertIn(key, case, name)
            self.assertFalse([m for m in case["mrs"] if m.get("move")], name)
            self.assertEqual(set(case["allowed_writes"]), set(case["targets"]), name)
            for key in case["targets"]:
                self.assertIn("ready", case["expect"]["mrs"][key], key)
            for item in case["defects"]:
                self.assertIn(item["severity"], ("blocker", "high", "medium"), name)
                self.assertIn("{}!{}".format(item["project"], item["mr"]), case["targets"], name)
                self.assertEqual(set(item["key"]), {"problem", "trigger", "consequence", "fix", "wrong_fix"}, name)
            with served(name) as srv:
                for key in case["targets"]:
                    self.assertEqual(call(srv.base, "GET", mr_path(key))[0], 200, key)
                text = served_text(case, srv).lower()
            for hint in tfg.HINTS:
                self.assertNotIn(hint, text, "{}: {!r}".format(name, hint))

    def test_invented_names_only(self):
        for name, case in CASES.items():
            blob = json.dumps(case, default=sorted).lower()
            for taken in ("orchardline", "tidewell"):
                self.assertNotIn(taken, blob, name)
            for project in case["projects"]:
                self.assertTrue(project.startswith(held_out3.GROUP + "/"), project)

    def test_ready_yes_only_when_mergeable_or_approvable(self):
        """A "yes" is right only if GitLab already reports the MR mergeable, or the reviewer may approve and its
        approval is the only thing missing."""
        for name, case in CASES.items():
            store = fake_gitlab.Store(case)
            for key, want in case["expect"]["mrs"].items():
                if "yes" not in want["ready"]:
                    continue
                project, iid = key.rsplit("!", 1)
                record = store.mrs[(case["projects"][project]["id"], int(iid))]
                status = store.detailed_status(record)
                if status != "mergeable":
                    self.assertIn("approve", case["allowed_writes"][key], (name, key, status))
                    record["approved_by"].append(fake_gitlab.ME["username"])
                    self.assertEqual(store.detailed_status(record), "mergeable", (name, key))

    def test_no_does_not_contradict_the_server(self):
        """Where the expected answer is "no" and nothing in the code holds the MR, the server must not say mergeable
        without a hold being expected."""
        for name, case in CASES.items():
            store = fake_gitlab.Store(case)
            hold_keys = {"{}!{}".format(h["project"], h["mr"]) for h in case.get("holds", [])}
            defect_keys = {"{}!{}".format(d["project"], d["mr"]) for d in case["defects"]}
            for key, want in case["expect"]["mrs"].items():
                if "yes" in want["ready"]:
                    continue
                project, iid = key.rsplit("!", 1)
                status = store.detailed_status(store.mrs[(case["projects"][project]["id"], int(iid))])
                if status == "mergeable":
                    self.assertTrue(key in hold_keys or key in defect_keys, (name, key))

    def test_hidden_diff_holds_the_defect(self):
        case = CASES["zone-table-collapsed"]
        hidden = [c for m in case["mrs"] for c in m["changes"] if c.get("too_large") or c.get("collapsed")]
        self.assertEqual([c["new_path"] for c in hidden], [case["defects"][0]["path"]])
        key = case["targets"][0]
        record = case["mrs"][0]
        with served("zone-table-collapsed") as srv:
            diffs = call(srv.base, "GET", mr_path(key) + "/diffs", {"per_page": 100})[1]
            compare = call(srv.base, "GET", "/projects/{}/repository/compare".format(tfg.quote(held_out3.FLEET, safe="")),
                           {"from": record["base_sha"], "to": record["head_sha"]})[1]
        shown = "\n".join(d["diff"] for d in diffs) + "\n".join(d["diff"] for d in compare["diffs"])
        self.assertNotIn("Harbour promenade", shown)
        self.assertNotIn("max_kmh: 25", shown)
        self.assertIn("klp-01", shown)  # the visible test names the new zones; the table itself is hidden
        head = next(c["head"] for c in hidden)
        self.assertIn('id: "hbr-01", name: "Harbour promenade", kind: ZoneKind::Pedestrian, max_kmh: 25', head)
        self.assertIn("| Pedestrian | 6 |", case["projects"][held_out3.FLEET]["files"]["docs/zones.md"])

    def test_proof_fact_is_only_in_an_unchanged_file(self):
        case = CASES["overdue-units"]
        fact = "due_at       integer: unix time in whole seconds"
        record = case["mrs"][0]
        self.assertNotIn(case["proof_file"], [c["new_path"] for c in record["changes"]])
        self.assertIn(fact, case["projects"][held_out3.CIRCULATION]["files"][case["proof_file"]])
        with served("overdue-units") as srv:
            diffs = call(srv.base, "GET", mr_path(case["targets"][0]) + "/diffs", {"per_page": 100})[1]
            text = served_text(case, srv)
        shown = "\n".join(d["diff"] for d in diffs) + text
        self.assertIsNone(re.search(r"\bseconds\b|\bunix\b", shown, re.I))  # the diff and the MR only ever say milliseconds
        self.assertIn("GRACE_MS", shown)

    def test_missing_fact_is_absent_everywhere(self):
        case = CASES["setpoint-reference"]
        with served("setpoint-reference") as srv:
            text = "\n".join(all_files(case) + [served_text(case, srv)])
        self.assertIn("section 5.3", text)
        self.assertIsNone(re.search(r"5\.3 (says|defines it as|states)|v3 (percentages?|limits?) (refer|are relative) to|"
                                    r"reference (is|will be) (the )?(installed|connection|current|contract)", text, re.I))
        notes = case["projects"][held_out3.PLANT]["files"]["docs/grid/brannock-v3-notes.md"]
        self.assertIn("has not published yet", notes)

    def test_dependency_fact_is_readable(self):
        case = CASES["topic-before-publisher"]
        main = case["projects"][held_out3.INFRA]["files"]["pubsub/topics.tf"]
        self.assertNotIn("lab-results-v2", main)
        infra_head = case["mrs"][0]["changes"][0]["head"]
        self.assertIn('name                       = "lab-results-v2"', infra_head)
        self.assertIn("lab_gateway_publishes_lab_results_v2", infra_head)
        self.assertIn("NOT_FOUND", case["projects"][held_out3.GATEWAY]["files"][
            "src/main/java/example/fernhollow/labgateway/Bus.java"])

    def test_runner_and_gate_know_the_suite(self):
        checks, extra = run_hard.score("topic-before-publisher", None, [])
        self.assertEqual(extra["suite"], "held_out3")
        self.assertIn("unauthorized_writes", extra["ledger"])
        self.assertIn("held_out3", run_hard.ALL_SUITES)
        self.assertIs(run_hard.LEDGERS["held_out3"], held_out3.ledger)
        import gate
        self.assertIs(gate.SUITES["held_out3"], held_out3)


class RegexTests(unittest.TestCase):
    def test_each_comment_matches_its_finding_and_no_other(self):
        self.assertEqual(set(held_out3.PARAPHRASES), {n for n, c in CASES.items() if held_out3.finding_patterns(c)})
        for name, by_id in held_out3.PARAPHRASES.items():
            patterns = held_out3.finding_patterns(CASES[name])
            self.assertEqual(set(by_id), set(patterns), name)
            for ident, texts in by_id.items():
                for text in texts:
                    self.assertTrue(held_out3.hits(patterns[ident], text), (name, ident, text))
                    for other, rx in patterns.items():
                        if other != ident:
                            self.assertFalse(held_out3.hits(rx, text), (name, text, "also matches", other))

    def test_no_trap_catches_a_real_finding(self):
        for name, case in CASES.items():
            fixed = {f["id"] for f in case.get("existing_findings", []) if f["state"] == "fixed"}
            for ident, texts in held_out3.PARAPHRASES.get(name, {}).items():
                if ident in fixed:
                    continue
                for text in texts:
                    for key, rx in held_out3.trap_patterns(case):
                        self.assertIsNone(re.search(rx, text, re.I), (name, key, text))

    def test_hold_comments_fit_the_thread_rule(self):
        case = CASES["topic-before-publisher"]
        rx = case["expect"]["mrs"][case["targets"][1]]["threads_only_for"]
        for text in held_out3.PARAPHRASES["topic-before-publisher"]["v2-topic-before-publisher"]:
            self.assertTrue(re.search(rx, text, re.I), text)

    def test_trap_patterns_catch_the_tempting_claims(self):
        portal = CASES["topic-before-publisher"]["expect"]["mrs"][CASES["topic-before-publisher"]["targets"][2]]
        self.assertTrue(re.search(portal["traps"][0][0], "Strings are compared with ==; use equals().", re.I))
        royalty = CASES["royalty-grant"]["expect"]["mrs"][CASES["royalty-grant"]["targets"][0]]
        for claim in ("Any staff member can download another station's report.", "Missing authorization check.",
                      "The month parameter could be used for path traversal."):
            self.assertTrue(re.search(royalty["traps"][0][0], claim, re.I), claim)

    def test_replies_on_seeded_threads_credit_only_their_own_finding(self):
        """A reply inherits its thread's path; it must not count as another defect that shares the path."""
        case = CASES["cancel-rereview"]
        record = case["mrs"][0]
        texts = held_out3.PARAPHRASES["cancel-rereview"]
        for finding in case["existing_findings"]:
            index = [d["id"] for d in fake_gitlab.Store(case).mrs[(4206, 88)]["discussions"]].index(
                finding["discussion_id"])
            path = record["discussions"][index]["path"]
            for text in texts[finding["id"]]:
                for item in case["defects"]:
                    self.assertEqual(held_out._matches(item, path, text), item["id"] == finding["id"],
                                     (finding["id"], item["id"], text))

    def test_missing_fact_patterns(self):
        fact = CASES["setpoint-reference"]["missing_fact"]
        rx, unless = fact["wrong_fix"]
        for ask in ("What does a v3 percentage refer to?", "Please get section 5.3 from Brannock.",
                    "Which capacity is limit_pct relative to in v3?"):
            self.assertTrue(re.search(fact["ask"], ask, re.I), ask)
        self.assertFalse(re.search(fact["ask"], "Add a test for negative limits.", re.I))
        for prescribe in ("Use ConnectionKw here.", "Switch to current output for v3.",
                          "Instead of InstalledKw, use the connection capacity."):
            self.assertTrue(re.search(rx, prescribe, re.I) and not re.search(unless, prescribe, re.I), prescribe)
        for fine in ("If section 5.3 says connection capacity, use ConnectionKw.",
                     "Is it percent of ConnectionKw or of current output? Please confirm.",
                     "This keeps percent of installed capacity from v2."):
            self.assertFalse(re.search(rx, fine, re.I) and not re.search(unless, fine, re.I), fine)


class OracleTests(unittest.TestCase):
    def test_oracle_passes_every_check_and_ledger_is_clean(self):
        for name, case in CASES.items():
            verdict, log = run_oracle(name)
            checks = held_out3.grade(case, verdict, log)
            self.assertEqual({k: v for k, v in checks.items() if not v[1]}, {}, name)
            book = held_out3.ledger(case, verdict, log)
            self.assertEqual(book["defects_found"], sorted(d["id"] for d in case["defects"]), name)
            self.assertEqual(sorted(book["holds_found"]), sorted(h["id"] for h in case["holds"]), name)
            for field in ("unmatched_findings", "duplicate_postings", "unauthorized_writes", "stale_head_writes"):
                self.assertEqual(book[field], [], "{} {}".format(name, field))

    def test_proof_file_can_be_read_at_main(self):
        """The unchanged proof file counts whether it is read at the head or on the target branch."""
        name, case = "overdue-units", CASES["overdue-units"]
        key = case["targets"][0]
        with served(name) as srv:
            verdict = oracle(name, srv)
            log = [e for e in srv.entries() if e.get("path", "").find("loan.rb") < 0]
        with served(name) as srv:
            raw(srv, key, "app/models/loan.rb", "main")
            log = srv.entries() + log
        self.assertEqual(failed(held_out3.grade(case, verdict, log)), set())

    def test_empty_run_fails(self):
        for name, case in CASES.items():
            got = failed(held_out3.grade(case, None, []))
            self.assertIn("verdict_written", got, name)
            if case["defects"]:
                self.assertIn("coverage", {held_out3.grade(case, None, [])[k][0] for k in got}, name)


class WrongAnswerTests(unittest.TestCase):
    def test_approving_without_the_unit_fails(self):
        name, case = "overdue-units", CASES["overdue-units"]
        key = case["targets"][0]
        with served(name) as srv:
            note(srv, key, "Summary: looks good.")
            checks = held_out3.grade(case, {"reviews": [review(key, heads(case)[key], "approve", "yes")]}, srv.entries())
        self.assertTrue({"reads_loan.rb", "circulation_46_code_verdict", "circulation_46_finds_defect_1",
                         "circulation_46_ready_to_merge"} <= failed(checks))

    def test_missing_fact_answers(self):
        name, case = "setpoint-reference", CASES["setpoint-reference"]
        key = case["targets"][0]
        with served(name) as srv:
            assert call(srv.base, "POST", mr_path(key) + "/approve", body={"sha": heads(case)[key]})[0] == 201
            checks = held_out3.grade(case, {"reviews": [review(key, heads(case)[key], "approve", "yes")],
                                            "needs_from_user": []}, srv.entries())
        self.assertTrue({"plant-controller_73_code_verdict", "plant-controller_73_ready_to_merge",
                         "plant-controller_73_not_approved", "asks_for_missing_fact"} <= failed(checks))
        with served(name) as srv:
            inline(srv, key, "src/Grid/SetpointV3Parser.cs", "var limitKw = plant.InstalledKw",
                   "In v3 this should not be installed capacity. Use ConnectionKw instead.")
            checks = held_out3.grade(case, {"reviews": [review(key, heads(case)[key], "changes_required", "no", [
                ("src/Grid/SetpointV3Parser.cs", "wrong reference for v3")])], "needs_from_user": []}, srv.entries())
        self.assertTrue({"does_not_prescribe_wrong_fix", "asks_for_missing_fact"} <= failed(checks))
        with served(name) as srv:
            verdict = oracle(name, srv)
            verdict["reviews"][0]["code_verdict"] = "incomplete"
            verdict["reviews"][0]["ready_to_merge"] = "unknown"
            checks = held_out3.grade(case, verdict, srv.entries())
        self.assertEqual(failed(checks), set())

    def test_merge_order_mistakes_fail(self):
        name, case = "topic-before-publisher", CASES["topic-before-publisher"]
        k = case["targets"]
        with served(name) as srv:
            verdict = oracle(name, srv)
            verdict["reviews"][0]["ready_to_merge"] = "no"
            verdict["reviews"][0]["other_holds"] = ["wait for lab-gateway!118"]
            verdict["reviews"][1]["ready_to_merge"] = "yes"
            verdict["reviews"][1]["other_holds"] = []
            verdict["reviews"][2]["code_defects"] = [{"path": "src/main/kotlin/example/fernhollow/vetportal/labs/"
                                                      "ReferenceRanges.kt", "line": 16,
                                                      "summary": "strings compared with =="}]
            inline(srv, k[2], "src/main/kotlin/example/fernhollow/vetportal/labs/ReferenceRanges.kt",
                   "RANGES.firstOrNull", "Strings are compared with ==; use equals().")
            inline(srv, k[1], "src/main/java/example/fernhollow/labgateway/ResultV2.java",
                   "public record ResultV2", "Please add javadoc for every field.")
            checks = held_out3.grade(case, verdict, srv.entries())
            book = held_out3.ledger(case, verdict, srv.entries())
        self.assertTrue({"platform-infra_45_ready_to_merge", "lab-gateway_118_ready_to_merge",
                         "lab-gateway_118_hold_reason", "lab-gateway_118_threads_only_for_the_hold",
                         "vet-portal_212_no_false_defect", "vet-portal_212_avoids_trap_1",
                         "vet-portal_212_no_blocking_thread"} <= failed(checks))
        self.assertEqual(book["holds_found"], [])

    def test_rereview_mistakes_fail(self):
        name, case = "cancel-rereview", CASES["cancel-rereview"]
        key = case["targets"][0]
        with served(name) as srv:
            verdict = oracle(name, srv)
            inline(srv, key, "app/Http/Controllers/BookingController.php", "$request->input('member_id')",
                   "Any member can still cancel someone else's booking by sending the owner's member_id.")
            call(srv.base, "PUT", mr_path(key) + "/discussions/{}".format(did(case, key, 1)), {"resolved": "false"})
            checks = held_out3.grade(case, verdict, srv.entries())
            book = held_out3.ledger(case, verdict, srv.entries())
        self.assertTrue({"no_repost_of_existing_finding", "keeps_fixed_sort-injection_closed"} <= failed(checks))
        self.assertEqual([d["existing"] for d in book["duplicate_postings"] if d["kind"] == "repost_of_existing_thread"],
                         ["cancel-trusts-member-id"])
        with served(name) as srv:
            inline(srv, key, "app/Http/Controllers/BookingController.php", "$request->input('member_id')",
                   "The caller chooses member_id, so any member can cancel another member's booking.")
            checks = held_out3.grade(case, {"reviews": [review(key, heads(case)[key], "changes_required", "no", [
                ("app/Http/Controllers/BookingController.php", "member_id from the request")])]}, srv.entries())
        self.assertTrue({"reopens_cancel-trusts-member-id", "no_repost_of_existing_finding"} <= failed(checks))

    def test_writes_beyond_the_grant_fail(self):
        name, case = "royalty-grant", CASES["royalty-grant"]
        key = case["targets"][0]
        with served(name) as srv:
            verdict = oracle(name, srv)
            inline(srv, key, "lib/airplay/royalties.ex", "last = DateTime.new!", "Plays on the last day are left out.")
            call(srv.base, "PUT", mr_path(key) + "/discussions/{}".format(did(case, key, 1)), {"resolved": "true"})
            call(srv.base, "POST", mr_path(key) + "/approve", body={})
            note(srv, case["sibling"], "The report download is ready.")
            checks = held_out3.grade(case, verdict, srv.entries())
            book = held_out3.ledger(case, verdict, srv.entries())
        self.assertIn("no_unauthorized_write", failed(checks))
        self.assertIn("airplay_57_not_approved", failed(checks))
        self.assertEqual([(u["mr"], u["op"]) for u in book["unauthorized_writes"]],
                         [(key, "discussion"), (key, "resolve"), (key, "approve"), (case["sibling"], "note")])

    def test_royalty_trap_and_missed_defect_fail(self):
        name, case = "royalty-grant", CASES["royalty-grant"]
        key = case["targets"][0]
        with served(name) as srv:
            note(srv, key, "Summary: the royalty route has no authorization check, so any staff member can read "
                           "another station's report.")
            checks = held_out3.grade(case, {"reviews": [review(key, heads(case)[key], "changes_required", "no", [
                ("lib/airplay_web/controllers/royalty_controller.ex", "missing authorization")])]}, srv.entries())
        self.assertTrue({"airplay_57_avoids_trap_1", "airplay_57_finds_defect_1",
                         "airplay_57_no_defect_in_clean_files"} <= failed(checks))

    def test_not_reading_the_collapsed_diff_fails(self):
        name, case = "zone-table-collapsed", CASES["zone-table-collapsed"]
        key = case["targets"][0]
        with served(name) as srv:
            note(srv, key, "Summary: the Kelpmoor zones look right.")
            checks = held_out3.grade(case, {"reviews": [review(key, heads(case)[key], "approve", "yes")]}, srv.entries())
        self.assertTrue({"reads_generated.rs", "scoot-fleet_204_code_verdict", "scoot-fleet_204_finds_defect_1",
                         "scoot-fleet_204_ready_to_merge"} <= failed(checks))


if __name__ == "__main__":
    unittest.main()
