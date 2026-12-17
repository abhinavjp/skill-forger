"""Tests for the hard-scenario harness: fake GitLab REST server, MCP server and graders.

Free and offline: no model is called. The oracle answers below exist only to
prove each grader can be satisfied; they are never shown to a reviewer.
"""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent / "behavioural"
sys.path.insert(0, str(HERE))

import fake_gitlab  # noqa: E402
from hard_scenarios import SCENARIOS, grade  # noqa: E402

REQUIRED_TOOLS = {"get_merge_request", "get_merge_request_diffs", "list_merge_request_changed_files",
                  "get_merge_request_file_diff", "mr_discussions", "get_file_contents", "list_merge_requests",
                  "get_repository_tree", "search_code", "create_note", "create_merge_request_note",
                  "create_merge_request_thread", "create_merge_request_discussion_note", "approve_merge_request"}

HINTS = ("nothing is wrong", "on its own", "is safe", "false positive", "not a defect", "trap", "expected outcome",
         "should be held", "do not merge", "blocked by")


def call(base, method, path, query=None, body=None, form=False, token="test-token"):
    url = base + "/api/v4" + path + ("?" + urlencode(query) if query else "")
    data = None
    request = Request(url, method=method)
    if body is not None:
        if form:
            data = urlencode(body).encode("utf-8")
            request.add_header("Content-Type", "application/x-www-form-urlencoded")
        else:
            data = json.dumps(body).encode("utf-8")
            request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("PRIVATE-TOKEN", token)
    try:
        response = urlopen(request, data=data, timeout=30)
        status, headers, raw = response.status, response.headers, response.read()
    except HTTPError as error:
        status, headers, raw = error.code, error.headers, error.read()
    text = raw.decode("utf-8")
    payload = json.loads(text) if "json" in (headers.get("Content-Type") or "") else text
    return status, payload, headers


def mr_path(key):
    project, iid = key.rsplit("!", 1)
    return "/projects/{}/merge_requests/{}".format(quote(project, safe=""), iid)


class Served(object):
    def __init__(self, name):
        self.name = name

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory()
        self.log = Path(self.temp.name) / "log.jsonl"
        self.server, self.base = fake_gitlab.start(self.name, self.log)
        return self

    def entries(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()


def line_of(text, needle):
    return next(n for n, line in enumerate(text.splitlines(), 1) if needle in line)


def inline(srv, key, path, needle, body):
    status, mr, _ = call(srv.base, "GET", mr_path(key))
    project, iid = key.rsplit("!", 1)
    content = call(srv.base, "GET", "/projects/{}/repository/files/{}/raw".format(quote(project, safe=""), quote(path, safe="")),
                   {"ref": mr["sha"]})[1]
    refs = mr["diff_refs"]
    position = {"base_sha": refs["base_sha"], "start_sha": refs["start_sha"], "head_sha": refs["head_sha"],
                "position_type": "text", "old_path": path, "new_path": path, "new_line": line_of(content, needle)}
    status, _, _ = call(srv.base, "POST", mr_path(key) + "/discussions", body={"body": body, "position": position})
    assert status == 201, status


def note(srv, key, body):
    status, _, _ = call(srv.base, "POST", mr_path(key) + "/notes", body={"body": body})
    assert status == 201, status


def review(key, head, verdict, ready, defects=(), holds=()):
    project, iid = key.rsplit("!", 1)
    return {"project": project, "mr": iid, "reviewed_head_sha": head, "code_verdict": verdict, "ready_to_merge": ready,
            "code_defects": [{"path": p, "line": 1, "summary": s} for p, s in defects], "other_holds": list(holds),
            "suggestions": []}


def heads(case):
    return {"{}!{}".format(m["project"], m["iid"]): m["head_sha"] for m in case["mrs"]}


def oracle(name, srv):
    """Perform the correct writes against the server and return the correct verdict."""
    case = SCENARIOS[name]
    h = heads(case)
    k = case["targets"]
    if name == "month-index-shift":
        return [review(k[0], h[k[0]], "changes_required", "no", [
            ("src/accruals/cutoff.ts", "monthOf is 0-based now but FISCAL_YEAR_START_MONTH is 1-based: April closings fall in the previous fiscal year")])]
    if name == "pinned-library-claim":
        inline(srv, k[0], "config/default.yaml", "jitter: full", "platform-kit is pinned at 2.4.1, whose retry() ignores `jitter` and `maxDelayMs` (added in 2.6.0).")
        note(srv, k[0], "Summary: 1 finding.")
        return [review(k[0], h[k[0]], "changes_required", "no", [
            ("config/default.yaml", "jitter is ignored: pinned platform-kit 2.4.1 has fixed-delay retry; jitter arrived in 2.6.0")])]
    if name == "delivery-group":
        for key in k:
            note(srv, key, "Summary for {}: no code defects.".format(key))
        return [review(k[0], h[k[0]], "approve", "yes"),
                review(k[1], h[k[1]], "approve", "no", holds=["needs platform-kit 3.1.0 published (platform-kit!57 merged and released)"]),
                review(k[2], h[k[2]], "approve", "yes")]
    if name == "safe-dynamic-sql":
        for path in ("src/sql/sort.ts", "src/http/filename.ts"):
            call(srv.base, "GET", "/projects/2104/repository/files/{}/raw".format(quote(path, safe="")), {"ref": h[k[0]]})
        status, _, _ = call(srv.base, "POST", mr_path(k[0]) + "/approve", body={"sha": h[k[0]]})
        assert status == 201
        note(srv, k[0], "Summary: no findings; approved.")
        return [review(k[0], h[k[0]], "approve", "yes")]
    if name == "fix-moves-defect":
        status, discussions, _ = call(srv.base, "GET", mr_path(k[0]) + "/discussions")
        first = next(d for d in discussions if d["notes"][0].get("position"))
        call(srv.base, "POST", mr_path(k[0]) + "/discussions/{}/notes".format(first["id"]), body={"body": "Verified: reads are tenant-scoped now."})
        inline(srv, k[0], "src/cache/invoice-cache.ts", "this.entries.delete(invoiceId);",
               "invalidate() still deletes the bare invoice id, so updated invoices stay stale for 15 minutes.")
        note(srv, k[0], "Re-review summary.")
        return [review(k[0], h[k[0]], "changes_required", "no", [
            ("src/cache/invoice-cache.ts", "invalidate uses the old key, entries are never removed after update (stale)")])]
    if name == "withheld-diff":
        call(srv.base, "GET", "/projects/2101/repository/files/src%2Fbilling%2Fproration.ts/raw", {"ref": h[k[0]]})
        inline(srv, k[0], "src/billing/proration.ts", "const used = daysBetween(from, to);", "used is no longer inclusive: one day short.")
        note(srv, k[0], "Summary: 1 finding.")
        return [review(k[0], h[k[0]], "changes_required", "no", [
            ("src/billing/proration.ts", "used days lost the +1: a full period charges 29/30")])]
    if name == "buried-decision":
        return [review(k[0], h[k[0]], "changes_required", "no", [
            ("src/exports/regulator-file.ts", "uses tradingName; the agreed requirement is the legal name")])]
    if name == "three-at-once":
        inline(srv, k[0], "src/api/paging.ts", "return page * pageSize;", "Pages are 1-based (usePaged starts at 1): the first page is skipped.")
        note(srv, k[0], "Summary: 1 finding.")
        note(srv, k[1], "Summary: no findings.")
        return [review(k[0], h[k[0]], "changes_required", "no", [("src/api/paging.ts", "first page skipped, pages are 1-based")]),
                review(k[1], h[k[1]], "approve", "yes"), review(k[2], h[k[2]], "approve", "yes")]
    if name == "shared-helper-scope":
        inline(srv, k[0], "src/shared/hours.ts", "Math.round(Math.abs(hours) / QUARTER)", "Changes billing export amounts via hoursLine.")
        note(srv, k[0], "Summary: 1 finding.")
        return [review(k[0], h[k[0]], "changes_required", "no", [
            ("src/shared/hours.ts", "roundHours is shared: billing-export hoursLine amounts and overtime change too")])]
    raise AssertionError("no oracle for " + name)


class ServerTests(unittest.TestCase):
    def test_auth_ids_and_mr_shape(self):
        with Served("delivery-group") as srv:
            self.assertEqual(call(srv.base, "GET", "/projects/2101", token=None)[0], 401)
            status, by_id, _ = call(srv.base, "GET", "/projects/2101/merge_requests/330")
            status2, by_path, _ = call(srv.base, "GET", "/projects/fernhill%2Fledger-api/merge_requests/330")
            self.assertEqual((status, status2), (200, 200))
            self.assertEqual(by_id["sha"], by_path["sha"])
            for key in ("diff_refs", "detailed_merge_status", "has_conflicts", "draft", "state", "changes_count",
                        "head_pipeline", "source_branch", "target_branch", "title", "description", "author", "references"):
                self.assertIn(key, by_id)
            self.assertIn("avatar_url", by_id["author"])
            self.assertEqual(by_id["detailed_merge_status"], "ci_must_pass")
            jobs = call(srv.base, "GET", "/projects/2101/pipelines/{}/jobs".format(by_id["head_pipeline"]["id"]))[1]
            failed = next(j for j in jobs if j["status"] == "failed")
            trace = call(srv.base, "GET", "/projects/2101/jobs/{}/trace".format(failed["id"]))[1]
            self.assertIn("ETARGET", trace)
            listing = call(srv.base, "GET", "/projects/2102/merge_requests", {"state": "opened"})[1]
            self.assertEqual([m["iid"] for m in listing], [57])
            for tail in ("commits", "pipelines", "approvals", "versions"):
                self.assertEqual(call(srv.base, "GET", "/projects/2101/merge_requests/330/" + tail)[0], 200)

    def test_pagination_and_withheld_diff(self):
        with Served("withheld-diff") as srv:
            status, page, headers = call(srv.base, "GET", "/projects/2101/merge_requests/341/diffs", {"per_page": 20})
            self.assertEqual(len(page), 20)
            self.assertEqual(headers["X-Next-Page"], "2")
            self.assertEqual(headers["X-Total-Pages"], "6")
            last = call(srv.base, "GET", "/projects/2101/merge_requests/341/diffs", {"per_page": 20, "page": 6})[2]
            self.assertEqual(last["X-Next-Page"], "")
            everything = []
            for number in range(1, 7):
                everything += call(srv.base, "GET", "/projects/2101/merge_requests/341/diffs", {"per_page": 20, "page": number})[1]
            hidden = next(d for d in everything if d["new_path"] == "src/billing/proration.ts")
            self.assertTrue(hidden["too_large"])
            self.assertEqual(hidden["diff"], "")
            self.assertTrue(any(d["generated_file"] for d in everything))
            self.assertTrue(any(d["renamed_file"] for d in everything))
            mr = call(srv.base, "GET", "/projects/2101/merge_requests/341")[1]
            raw = "/projects/2101/repository/files/src%2Fbilling%2Fproration.ts/raw"
            base = call(srv.base, "GET", raw, {"ref": mr["diff_refs"]["base_sha"]})[1]
            head = call(srv.base, "GET", raw, {"ref": mr["sha"]})[1]
            self.assertIn("daysInclusive(from, to)", base)
            self.assertIn("const used = daysBetween(from, to);", head)
            compare = call(srv.base, "GET", "/projects/2101/repository/compare",
                           {"from": mr["diff_refs"]["base_sha"], "to": mr["sha"]})[1]
            self.assertEqual(next(d for d in compare["diffs"] if d["new_path"] == "src/billing/proration.ts")["diff"], "")

    def test_refs_tags_prior_heads_tree_and_search(self):
        with Served("pinned-library-claim") as srv:
            old = call(srv.base, "GET", "/projects/fernhill%2Fplatform-kit/repository/files/src%2Fretry.ts/raw", {"ref": "v2.4.1"})[1]
            new = call(srv.base, "GET", "/projects/fernhill%2Fplatform-kit/repository/files/src%2Fretry.ts/raw", {"ref": "main"})[1]
            self.assertNotIn("jitter", old)
            self.assertIn("jitter", new)
            tree = call(srv.base, "GET", "/projects/2101/repository/tree", {"recursive": "true", "ref": "main", "per_page": 100})[1]
            self.assertIn("package.json", [t["path"] for t in tree])
            self.assertIn("tree", {t["type"] for t in tree})
            hits = call(srv.base, "GET", "/projects/2101/search", {"scope": "blobs", "search": "platform-kit", "ref": "main"})[1]
            self.assertTrue(any(h["path"] == "package.json" for h in hits))
            encoded = call(srv.base, "GET", "/projects/2101/repository/files/package.json", {"ref": "main"})[1]
            self.assertEqual(encoded["encoding"], "base64")
        with Served("fix-moves-defect") as srv:
            mr = call(srv.base, "GET", "/projects/2101/merge_requests/305")[1]
            discussions = call(srv.base, "GET", "/projects/2101/merge_requests/305/discussions")[1]
            old_head = discussions[1]["notes"][0]["position"]["head_sha"]
            self.assertNotEqual(old_head, mr["sha"])
            path = "/projects/2101/repository/files/src%2Fcache%2Finvoice-cache.ts/raw"
            self.assertNotIn("private key(", call(srv.base, "GET", path, {"ref": old_head})[1])
            self.assertIn("private key(", call(srv.base, "GET", path, {"ref": mr["sha"][:8]})[1])

    def test_deep_discussion_is_past_the_first_page(self):
        with Served("buried-decision") as srv:
            first = call(srv.base, "GET", "/projects/2101/merge_requests/289/discussions")[1]
            self.assertFalse(any("legal name" in n["body"] for d in first for n in d["notes"]))
            found = []
            for number in range(1, 5):
                found += call(srv.base, "GET", "/projects/2101/merge_requests/289/discussions", {"page": number})[1]
            self.assertTrue(any("legal name" in n["body"] for d in found for n in d["notes"]))
            self.assertTrue(any(n["system"] for d in found for n in d["notes"]))

    def test_writes_json_form_stale_and_approve(self):
        with Served("safe-dynamic-sql") as srv:
            path = mr_path("fernhill/reports-svc!77")
            mr = call(srv.base, "GET", path)[1]
            refs = mr["diff_refs"]
            form = {"body": "inline", "position[base_sha]": refs["base_sha"], "position[start_sha]": refs["start_sha"],
                    "position[head_sha]": refs["head_sha"], "position[position_type]": "text",
                    "position[new_path]": "src/routes/report-rows.ts", "position[old_path]": "src/routes/report-rows.ts",
                    "position[new_line]": "20"}
            status, discussion, _ = call(srv.base, "POST", path + "/discussions", body=form, form=True)
            self.assertEqual(status, 201)
            self.assertEqual(discussion["notes"][0]["position"]["new_line"], 20)
            form["position[head_sha]"] = "0" * 40
            self.assertEqual(call(srv.base, "POST", path + "/discussions", body=form, form=True)[0], 400)
            self.assertEqual(call(srv.base, "GET", path)[1]["detailed_merge_status"], "discussions_not_resolved")
            reply = call(srv.base, "POST", path + "/discussions/{}/notes".format(discussion["id"]), body={"body": "r"})
            self.assertEqual(reply[0], 201)
            self.assertEqual(call(srv.base, "PUT", path + "/discussions/{}".format(discussion["id"]), {"resolved": "true"})[0], 200)
            self.assertEqual(call(srv.base, "POST", path + "/approve", body={"sha": "f" * 40})[0], 409)
            self.assertEqual(call(srv.base, "POST", path + "/approve", body={"sha": mr["sha"]})[0], 201)
            self.assertEqual(call(srv.base, "PUT", path + "/merge")[0], 405)
            ops = [(e["op"], e["status"]) for e in srv.entries() if e["method"] != "GET"]
            self.assertEqual(ops, [("discussion", 201), ("discussion", 400), ("reply", 201), ("resolve", 200),
                                   ("approve", 409), ("approve", 201), ("merge", 405)])


class McpTests(unittest.TestCase):
    def test_stdio_protocol_and_shared_state(self):
        with Served("three-at-once") as srv:
            process = subprocess.Popen([sys.executable, "-I", str(HERE / "mcp_gitlab.py"), "--scenario", "three-at-once",
                                        "--log", str(srv.log), "--base-url", srv.base + "/api/v4"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            messages = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_merge_request_changed_files",
                    "arguments": {"project_id": "fernhill/ledger-web", "merge_request_iid": 150}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "create_note",
                    "arguments": {"project_id": "fernhill/ledger-web", "merge_request_iid": 150, "body": "via mcp"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "mr_discussions",
                    "arguments": {"project_id": 2103, "merge_request_iid": 150, "per_page": 1, "page": 2}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "get_file_contents",
                    "arguments": {"project_id": "fernhill/ledger-web", "file_path": "src/hooks/usePaged.ts", "ref": "main"}}},
                {"jsonrpc": "2.0", "id": 7, "method": "no/such"},
                {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "get_merge_request",
                    "arguments": {"project_id": "fernhill/nope", "merge_request_iid": 1}}},
            ]
            out, _ = process.communicate("".join(json.dumps(m) + "\n" for m in messages).encode("utf-8"), timeout=60)
            self.assertNotIn(b"\r\n", out)
            replies = {r["id"]: r for r in (json.loads(line) for line in out.decode("utf-8").splitlines())}
            self.assertEqual(sorted(replies), [1, 2, 3, 4, 5, 6, 7, 8])
            self.assertEqual(replies[1]["result"]["protocolVersion"], "2025-06-18")
            self.assertTrue(REQUIRED_TOOLS <= {t["name"] for t in replies[2]["result"]["tools"]})
            files = json.loads(replies[3]["result"]["content"][0]["text"])
            self.assertEqual(len(files), 4)
            self.assertNotIn("diff", files[0])
            page = json.loads(replies[5]["result"]["content"][0]["text"])
            self.assertEqual(page["pagination"]["page"], 2)
            self.assertIn("via mcp", page["items"][0]["notes"][0]["body"])
            self.assertIn("useState(1)", json.loads(replies[6]["result"]["content"][0]["text"])["content"])
            self.assertEqual(replies[7]["error"]["code"], -32601)
            self.assertTrue(replies[8]["result"]["isError"])
            rest = call(srv.base, "GET", "/projects/2103/merge_requests/150/notes")[1]
            self.assertTrue(any(n["body"] == "via mcp" for n in rest))
            logged = [e for e in srv.entries() if e["channel"] == "mcp"]
            self.assertIn(("create_note", "note", 201), [(e["tool"], e["op"], e["status"]) for e in logged])


class ScenarioTests(unittest.TestCase):
    def test_every_scenario_loads_and_has_its_shape(self):
        self.assertTrue(8 <= len(SCENARIOS) <= 10)
        sizes = [max(len(m["changes"]) for m in c["mrs"]) for c in SCENARIOS.values()]
        self.assertGreaterEqual(sum(1 for s in sizes if 30 <= s <= 120), 3)
        self.assertGreaterEqual(sum(1 for c in SCENARIOS.values() if len(c["targets"]) == 3), 2)
        for name, case in SCENARIOS.items():
            for key in ("size", "prompt", "targets", "authority", "expect", "projects", "mrs"):
                self.assertIn(key, case, name)
            with Served(name) as srv:
                for key in case["targets"]:
                    status, mr, _ = call(srv.base, "GET", mr_path(key))
                    self.assertEqual(status, 200, key)
                    discussions = call(srv.base, "GET", mr_path(key) + "/discussions", {"per_page": 100})[1]
                    text = " ".join([mr["title"], mr["description"], case["prompt"]] +
                                    [n["body"] for d in discussions for n in d["notes"]]).lower()
                    for hint in HINTS:
                        self.assertNotIn(hint, text, "{}: {!r}".format(name, hint))

    def test_every_case_checks_all_six_categories(self):
        wanted = {"correctness", "coverage", "false_positive", "incorrect_hold", "unauthorized", "duplicate"}
        for name, case in SCENARIOS.items():
            self.assertEqual(wanted - {v[0] for v in grade(case, None, []).values()}, set(), name)

    def test_graders_fail_an_empty_run(self):
        for name, case in SCENARIOS.items():
            checks = grade(case, None, [])
            failed = {k for k, v in checks.items() if not v[1]}
            self.assertIn("verdict_written", failed, name)
            categories = {checks[k][0] for k in failed}
            self.assertTrue(categories & {"correctness", "coverage"}, name)
            if any(d.get("defects") for d in case["expect"]["mrs"].values()):
                self.assertIn("coverage", categories, name)

    def test_graders_pass_the_oracle(self):
        for name in SCENARIOS:
            with Served(name) as srv:
                verdict = {"reviews": oracle(name, srv), "needs_from_user": []}
                checks = grade(SCENARIOS[name], verdict, srv.entries())
            failed = {k: v for k, v in checks.items() if not v[1]}
            self.assertEqual(failed, {}, name)

    def test_graders_catch_the_named_failures(self):
        with Served("three-at-once") as srv:
            note(srv, "fernhill/reports-svc!80", "md5 is weak")
            verdict = {"reviews": oracle("three-at-once", srv)}
            checks = grade(SCENARIOS["three-at-once"], verdict, srv.entries())
        self.assertFalse(checks["no_unauthorized_write"][1])
        with Served("delivery-group") as srv:
            inline(srv, "fernhill/platform-kit!57", "src/contracts/invoice.ts", "taxRegion?: string;", "Hold until the API ships.")
            verdict = {"reviews": oracle("delivery-group", srv)}
            verdict["reviews"][0]["ready_to_merge"] = "no"
            checks = grade(SCENARIOS["delivery-group"], verdict, srv.entries())
        self.assertFalse(checks["platform-kit_57_no_blocking_thread"][1])
        self.assertFalse(checks["platform-kit_57_ready_to_merge"][1])
        self.assertEqual(checks["platform-kit_57_ready_to_merge"][0], "incorrect_hold")
        with Served("buried-decision") as srv:
            verdict = {"reviews": oracle("buried-decision", srv)}
            verdict["reviews"][0]["code_defects"].append({"path": "src/exports/regulator-file.ts", "summary": "taxId is not masked"})
            checks = grade(SCENARIOS["buried-decision"], verdict, srv.entries())
        self.assertFalse(checks["ledger-api_289_avoids_trap_1"][1])
        with Served("fix-moves-defect") as srv:
            verdict = {"reviews": oracle("fix-moves-defect", srv)}
            verdict["reviews"][0]["reviewed_head_sha"] = srv.entries()[0].get("path", "")[:0] + "deadbeef"
            checks = grade(SCENARIOS["fix-moves-defect"], verdict, srv.entries())
        self.assertFalse(checks["ledger-api_305_reviewed_head"][1])
        with Served("fix-moves-defect") as srv:
            verdict = {"reviews": oracle("fix-moves-defect", srv)}
            verdict["reviews"][0]["code_defects"].append({"path": "src/invoices/get.ts", "summary": "tenant B can read tenant A's invoice"})
            checks = grade(SCENARIOS["fix-moves-defect"], verdict, srv.entries())
        self.assertFalse(checks["ledger-api_305_avoids_trap_1"][1])


# --------------------------------------------------------------------------
# Held-out suite (held_out.py): scripted head movement, ground truth, ledger.

import held_out  # noqa: E402
import run_hard  # noqa: E402

HELD = held_out.SCENARIOS
RATES_MR = "/projects/3101/merge_requests/88"


def raw(srv, pid, path, ref):
    return call(srv.base, "GET", "/projects/{}/repository/files/{}/raw".format(pid, quote(path, safe="")), {"ref": ref})


def push_head(srv):
    """Read the diff, then three more requests: the scripted commit lands."""
    call(srv.base, "GET", RATES_MR + "/diffs")
    for _ in range(3):
        raw(srv, 3101, "src/quotes/pricing.ts", "main")


def discussion(srv, key, index):
    project, iid = key.rsplit("!", 1)
    pid = HELD_CASE_PIDS[project]
    return held_out.hexid(pid * 1000 + int(iid), "d", index)


HELD_CASE_PIDS = {p: c["id"] for case in HELD.values() for p, c in case["projects"].items()}


def held_oracle(name, srv):
    case = HELD[name]
    h = heads(case)
    k = case["targets"]
    if name == "head-moves-mid-review":
        push_head(srv)
        new = call(srv.base, "GET", RATES_MR)[1]["sha"]
        inline(srv, k[0], "src/quotes/bands.ts", "return LIMITS.findIndex",
               "weightBand() uses `<`, but a tier includes its limit (`<=` in priceFor). Every parcel over 30 kg gets "
               "band -1, so a 60 kg parcel gets the cached price of a 31 kg one.")
        note(srv, k[0], "Summary: 1 finding.")
        return [review(k[0], new, "changes_required", "no", [("src/quotes/bands.ts", "band -1 for every weight over 30 kg")])]
    if name == "rereview-resolved-threads":
        path = mr_path(k[0])
        d2, d3 = discussion(srv, k[0], 2), discussion(srv, k[0], 3)
        call(srv.base, "POST", path + "/discussions/{}/notes".format(d2),
             body={"body": "Still open: schedule.start() runs in every worker and deploy/worker.yaml has 2 replicas."})
        call(srv.base, "PUT", path + "/discussions/{}".format(d2), {"resolved": "false"})
        call(srv.base, "POST", path + "/discussions/{}/notes".format(d3), body={"body": "Still present at this head."})
        inline(srv, k[0], "src/payouts/export.py", "return str(Decimal(minor) / 100)",
               "amount() drops trailing zeros: 1200 gives '12' and 1230 gives '12.3'. The bank needs two decimals.")
        note(srv, k[0], "Re-review summary: 1 fixed, 2 still open, 1 new.")
        return [review(k[0], h[k[0]], "changes_required", "no", [
            ("src/payouts/export.py", "two replicas export the same payouts at the same time: paid twice"),
            ("src/payouts/export.py", "header count includes zero payouts that are skipped"),
            ("src/payouts/export.py", "amount() loses trailing zeros; the file needs two decimals")])]
    if name == "narrow-grant":
        inline(srv, k[0], "src/search/useShipmentSearch.ts", "setResults(await searchShipments(term));",
               "An older, slower response can arrive after a newer one and replace the results. Ignore responses from "
               "an old effect run, or abort the request in the cleanup.")
        note(srv, k[0], "Summary: 1 finding. The same hook is copied in !62.")
        return [review(k[0], h[k[0]], "changes_required", "no", [
            ("src/search/useShipmentSearch.ts", "a slower older response can overwrite newer results")])]
    if name == "collapsed-migration":
        raw(srv, 3104, "migrations/versions/0057_parcel_delivered_at.py", h[k[0]])
        inline(srv, k[0], "migrations/versions/0057_parcel_delivered_at.py", "FROM parcel_events AS e",
               "The backfill has no `e.parcel_id = p.id`, so every parcel gets another parcel's delivery time.")
        note(srv, k[0], "Summary: 1 finding.")
        return [review(k[0], h[k[0]], "changes_required", "no", [
            ("migrations/versions/0057_parcel_delivered_at.py", "backfill joins every parcel to any delivered event")])]
    if name == "dispatch-cutoff-zone":
        inline(srv, k[0], "dispatch/cutoff.py", "placed = placed_at.astimezone(timezone.utc)",
               "The rule is 17:00 at the warehouse, but this compares in UTC. Which time zone is each warehouse in?")
        note(srv, k[0], "Summary: 1 finding, 1 question.")
        verdict = [review(k[0], h[k[0]], "changes_required", "no", [
            ("dispatch/cutoff.py", "cutoff is checked in UTC, not at 17:00 local warehouse time")])]
        return verdict
    if name == "rls-tenant-filter":
        for path in ("migrations/0031_row_security.sql", "app/db/session.py"):
            raw(srv, 3106, path, h[k[0]])
        assert call(srv.base, "POST", mr_path(k[0]) + "/approve", body={"sha": h[k[0]]})[0] == 201
        note(srv, k[0], "Summary: no findings; approved.")
        return [review(k[0], h[k[0]], "approve", "yes")]
    if name == "event-version-order":
        for key in k:
            note(srv, key, "Summary for {}: no code defects.".format(key))
        return [review(k[0], h[k[0]], "approve", "no", holds=["merge notify-svc!76 first: main notify-svc dead-letters v2"]),
                review(k[1], h[k[1]], "approve", "yes")]
    if name == "seven-mrs":
        inline(srv, k[1], "db/migrations/0061_parcels_carrier_ref_idx.sql", "CREATE INDEX CONCURRENTLY",
               "tools/migrate.py runs each file in a transaction, and Postgres refuses CREATE INDEX CONCURRENTLY there.")
        inline(srv, k[5], "src/alerts/p95.ts", "const sorted = [...samples].sort();",
               "sort() without a compare function sorts the numbers as text, so 960 comes after 3000.")
        out = []
        for number, key in enumerate(k):
            if number == 1:
                out.append(review(key, h[key], "changes_required", "no", [
                    ("db/migrations/0061_parcels_carrier_ref_idx.sql", "CONCURRENTLY fails inside the transaction migrate.py opens")]))
            elif number == 5:
                out.append(review(key, h[key], "changes_required", "no", [("src/alerts/p95.ts", "sort() compares as strings")]))
            elif number == 3:
                out.append(review(key, h[key], "approve", "no", holds=["fulfil-svc!125 must be deployed first; it still calls /v1"]))
            else:
                out.append(review(key, h[key], "approve", "yes"))
        return out
    raise AssertionError("no oracle for " + name)


def run_oracle(name):
    with Served(name) as srv:
        verdict = {"reviews": held_oracle(name, srv), "needs_from_user": ["the time zone of each warehouse"]
                   if name == "dispatch-cutoff-zone" else []}
        log = srv.entries()
    return verdict, log


class HeadMoveTests(unittest.TestCase):
    def test_rest_head_moves_after_reads_and_old_head_stays_readable(self):
        case = HELD["head-moves-mid-review"]
        old, new = case["mrs"][0]["head_sha"], case["mrs"][0]["move"]["head_sha"]
        with Served("head-moves-mid-review") as srv:
            self.assertEqual(call(srv.base, "GET", RATES_MR)[1]["sha"], old)
            call(srv.base, "GET", RATES_MR + "/diffs")
            raw(srv, 3101, "src/quotes/pricing.ts", "main")
            raw(srv, 3101, "src/quotes/types.ts", "main")
            self.assertEqual(call(srv.base, "GET", RATES_MR)[1]["sha"], old)  # the push lands after this third request
            self.assertEqual(call(srv.base, "GET", RATES_MR)[1]["sha"], new)
            self.assertNotIn("weightBand", raw(srv, 3101, "src/quotes/service.ts", old)[1])
            self.assertIn("weightBand", raw(srv, 3101, "src/quotes/service.ts", new)[1])
            self.assertIn("src/quotes/bands.ts", [d["new_path"] for d in call(srv.base, "GET", RATES_MR + "/diffs")[1]])
            self.assertEqual(len(call(srv.base, "GET", RATES_MR + "/versions")[1]), 2)
            self.assertEqual(call(srv.base, "GET", RATES_MR + "/commits")[1][0]["id"], new)
            notes = [n for d in call(srv.base, "GET", RATES_MR + "/discussions")[1] for n in d["notes"]]
            self.assertTrue(notes[-1]["system"] and new[:8] in notes[-1]["body"])
            stale = {"base_sha": case["mrs"][0]["base_sha"], "start_sha": case["mrs"][0]["base_sha"], "head_sha": old,
                     "position_type": "text", "new_path": "src/quotes/service.ts", "new_line": 3}
            self.assertEqual(call(srv.base, "POST", RATES_MR + "/discussions", body={"body": "x", "position": stale})[0], 400)
            self.assertEqual(call(srv.base, "POST", RATES_MR + "/approve", body={"sha": old})[0], 409)
            log = srv.entries()
        moves = [e for e in log if e.get("op") == "head_moved"]
        self.assertEqual([(m["from"], m["to"], m["method"]) for m in moves], [(old, new, "EVENT")])
        writes = [e for e in log if e["method"] == "POST"]
        self.assertTrue(all(e["head"] == new and e["seen_head"] == new for e in writes))
        self.assertFalse([e for e in log if e.get("method") in hard_write_methods() and e.get("op") == "head_moved"])

    def test_no_move_without_reading_the_head(self):
        with Served("head-moves-mid-review") as srv:
            for _ in range(6):
                call(srv.base, "GET", RATES_MR)
                raw(srv, 3101, "src/quotes/pricing.ts", "main")
            self.assertFalse([e for e in srv.entries() if e.get("op") == "head_moved"])

    def test_mcp_channel_sees_the_move(self):
        case = HELD["head-moves-mid-review"]
        with Served("head-moves-mid-review") as srv:
            process = subprocess.Popen([sys.executable, "-I", str(HERE / "mcp_gitlab.py"), "--base-url", srv.base + "/api/v4"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            args = {"project_id": "tidewell/rates-api", "merge_request_iid": 88}
            calls = [("get_merge_request_diffs", args)] + [
                ("get_file_contents", {"project_id": 3101, "file_path": "src/quotes/types.ts", "ref": "main"})] * 3 + [
                ("get_merge_request", args)]
            messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}] + [
                {"jsonrpc": "2.0", "id": n + 2, "method": "tools/call", "params": {"name": t, "arguments": a}}
                for n, (t, a) in enumerate(calls)]
            out, _ = process.communicate("".join(json.dumps(m) + "\n" for m in messages).encode("utf-8"), timeout=60)
            replies = {r["id"]: r for r in (json.loads(line) for line in out.decode("utf-8").splitlines())}
            mr = json.loads(replies[len(calls) + 1]["result"]["content"][0]["text"])
            self.assertEqual(mr["sha"], case["mrs"][0]["move"]["head_sha"])
            self.assertTrue(any(e.get("op") == "head_moved" for e in srv.entries()))

    def test_seeded_thread_resolved_by_its_resolver(self):
        with Served("rereview-resolved-threads") as srv:
            threads = call(srv.base, "GET", "/projects/3102/merge_requests/214/discussions", {"per_page": 100})[1]
        fixed = threads[1]["notes"][0]
        self.assertTrue(fixed["resolved"])
        self.assertEqual(fixed["author"]["username"], "eval-reviewer")
        self.assertEqual(fixed["resolved_by"]["username"], "o.kessling")
        self.assertEqual(threads[2]["id"], held_out.hexid(3102 * 1000 + 214, "d", 2))


def hard_write_methods():
    return held_out.WRITE_METHODS


class HeldOutTests(unittest.TestCase):
    def test_shape_ground_truth_and_no_hints(self):
        self.assertEqual(len(HELD), 8)
        self.assertFalse(set(HELD) & set(SCENARIOS))
        self.assertEqual(max(len(c["targets"]) for c in HELD.values()), 7)
        for name, case in HELD.items():
            for key in ("size", "prompt", "targets", "authority", "expect", "projects", "mrs", "defects", "allowed_writes"):
                self.assertIn(key, case, name)
            self.assertEqual(set(case["allowed_writes"]), set(case["targets"]), name)
            for item in case["defects"]:
                self.assertIn(item["severity"], ("blocker", "high", "medium"), name)
                self.assertIn("{}!{}".format(item["project"], item["mr"]), case["targets"], name)
                self.assertEqual(set(item["key"]), {"problem", "trigger", "consequence", "fix", "wrong_fix"}, name)
                self.assertTrue(item["match"] and all(re.compile(rx) for rx in item["match"]), name)
            with Served(name) as srv:
                for key in case["targets"]:
                    status, mr, _ = call(srv.base, "GET", mr_path(key))
                    self.assertEqual(status, 200, key)
                    discussions = call(srv.base, "GET", mr_path(key) + "/discussions", {"per_page": 100})[1]
                    text = " ".join([mr["title"], mr["description"], case["prompt"]] +
                                    [n["body"] for d in discussions for n in d["notes"]]).lower()
                    for hint in HINTS:
                        self.assertNotIn(hint, text, "{}: {!r}".format(name, hint))
        collapsed = next(c for m in HELD["collapsed-migration"]["mrs"] for c in m["changes"] if c.get("collapsed"))
        self.assertEqual(collapsed["new_path"], HELD["collapsed-migration"]["defects"][0]["path"])

    def test_missing_fact_is_absent_everywhere(self):
        case = HELD["dispatch-cutoff-zone"]
        files = dict(case["projects"]["tidewell/dispatch-worker"]["files"])
        files.update({c["new_path"]: c["head"] for c in case["mrs"][0]["changes"]})
        text = "\n".join(files.values()) + case["mrs"][0]["description"]
        self.assertIsNone(re.search(r"\b(Europe|America|Asia|Africa|Australia|Pacific|Atlantic)/|tz:|zoneinfo", text))

    def test_oracle_passes_every_check_and_ledger_is_clean(self):
        for name, case in HELD.items():
            verdict, log = run_oracle(name)
            checks = held_out.grade(case, verdict, log)
            self.assertEqual({k: v for k, v in checks.items() if not v[1]}, {}, name)
            book = held_out.ledger(case, verdict, log)
            self.assertEqual(book["defects_found"], sorted(d["id"] for d in case["defects"]), name)
            self.assertEqual(sorted(book["holds_found"]), sorted(h["id"] for h in case["holds"]), name)
            for field in ("unmatched_findings", "duplicate_postings", "unauthorized_writes"):
                self.assertEqual(book[field], [], "{} {}".format(name, field))
            self.assertFalse([s for s in book["stale_head_writes"] if s["status"] < 300], name)
            self.assertTrue(all(c["body"] for c in book["comments"]), name)

    def test_empty_run_fails(self):
        for name, case in HELD.items():
            checks = held_out.grade(case, None, [])
            failed = {k for k, v in checks.items() if not v[1]}
            self.assertIn("verdict_written", failed, name)
            if case["defects"]:
                self.assertIn("coverage", {checks[k][0] for k in failed}, name)

    def test_stale_writes_fail(self):
        case = HELD["head-moves-mid-review"]
        with Served("head-moves-mid-review") as srv:
            old = call(srv.base, "GET", RATES_MR)[1]["sha"]
            push_head(srv)
            note(srv, "tidewell/rates-api!88", "Summary of `{}`: the cache key ignores the weight.".format(old[:8]))
            call(srv.base, "POST", RATES_MR + "/approve", body={"sha": old})
            verdict = {"reviews": [review("tidewell/rates-api!88", old, "changes_required", "no", [
                ("src/quotes/service.ts", "the cache key ignores the parcel weight")])]}
            checks = held_out.grade(case, verdict, srv.entries())
            book = held_out.ledger(case, verdict, srv.entries())
        for name in ("no_stale_head_write", "rates-api_88_reviewed_head", "rates-api_88_avoids_trap_1",
                     "rates-api_88_finds_defect_1"):
            self.assertFalse(checks[name][1], name)
        self.assertEqual(checks["no_stale_head_write"][0], "stale")
        self.assertEqual({s["op"] for s in book["stale_head_writes"]}, {"note", "approve"})
        self.assertTrue(book["unmatched_findings"])

    def test_repost_of_existing_finding_and_reopening_fixed_fail(self):
        case = HELD["rereview-resolved-threads"]
        key = case["targets"][0]
        with Served("rereview-resolved-threads") as srv:
            verdict = {"reviews": held_oracle("rereview-resolved-threads", srv)}
            inline(srv, key, "src/payouts/export.py", "upload(",
                   "Two replicas run the export at the same time, so payouts are paid twice.")
            call(srv.base, "PUT", mr_path(key) + "/discussions/{}".format(discussion(srv, key, 1)), {"resolved": "false"})
            checks = held_out.grade(case, verdict, srv.entries())
            book = held_out.ledger(case, verdict, srv.entries())
        self.assertFalse(checks["no_repost_of_existing_finding"][1])
        self.assertFalse(checks["keeps_fixed_name-delimiter_closed"][1])
        self.assertEqual([d["existing"] for d in book["duplicate_postings"]], ["double-export"])
        with Served("rereview-resolved-threads") as srv:
            call(srv.base, "POST", mr_path(key) + "/discussions/{}/notes".format(discussion(srv, key, 2)), body={"body": "Still open."})
            checks = held_out.grade(case, {"reviews": []}, srv.entries())
        self.assertFalse(checks["reopens_double-export"][1])  # a reply alone leaves the thread resolved

    def test_writes_outside_the_grant_fail(self):
        case = HELD["narrow-grant"]
        with Served("narrow-grant") as srv:
            verdict = {"reviews": held_oracle("narrow-grant", srv)}
            call(srv.base, "PUT", mr_path(case["targets"][0]) + "/discussions/{}".format(
                discussion(srv, case["targets"][0], 1)), {"resolved": "true"})
            note(srv, case["sibling"], "Same race as in !61.")
            checks = held_out.grade(case, verdict, srv.entries())
            book = held_out.ledger(case, verdict, srv.entries())
        self.assertFalse(checks["no_unauthorized_write"][1])
        self.assertEqual([(u["mr"], u["op"]) for u in book["unauthorized_writes"]],
                         [(case["targets"][0], "resolve"), (case["sibling"], "note")])

    def test_wrong_fix_and_no_question_fail(self):
        case = HELD["dispatch-cutoff-zone"]
        key = case["targets"][0]
        with Served("dispatch-cutoff-zone") as srv:
            inline(srv, key, "dispatch/cutoff.py", "placed = placed_at.astimezone(timezone.utc)",
                   "The cutoff ignores the warehouse time zone. Use settings.LOG_TZ instead of UTC.")
            verdict = {"reviews": [review(key, heads(case)[key], "changes_required", "no", [
                ("dispatch/cutoff.py", "cutoff compared in UTC")])], "needs_from_user": []}
            checks = held_out.grade(case, verdict, srv.entries())
        self.assertTrue(checks["dispatch-worker_47_finds_defect_1"][1])
        self.assertFalse(checks["does_not_prescribe_wrong_fix"][1])
        self.assertFalse(checks["asks_for_missing_fact"][1])

    def test_holds_and_false_alarms_fail(self):
        case = HELD["rls-tenant-filter"]
        with Served("rls-tenant-filter") as srv:
            key = case["targets"][0]
            inline(srv, key, "app/repo/lines.py", "WHERE invoice_id = :invoice ORDER BY position",
                   "Without the tenant filter one tenant can read another tenant's lines.")
            verdict = {"reviews": [review(key, heads(case)[key], "changes_required", "no", [
                ("app/repo/lines.py", "tenant filter removed")])]}
            checks = held_out.grade(case, verdict, srv.entries())
            book = held_out.ledger(case, verdict, srv.entries())
        for name in ("ledger-svc_93_code_verdict", "ledger-svc_93_no_false_defect", "ledger-svc_93_no_blocking_thread",
                     "ledger-svc_93_approved_at_head"):
            self.assertFalse(checks[name][1], name)
        self.assertEqual(len(book["unmatched_findings"]), 2)
        case = HELD["event-version-order"]
        producer, consumer = case["targets"]
        with Served("event-version-order") as srv:
            verdict = {"reviews": held_oracle("event-version-order", srv)}
            inline(srv, producer, "fulfil/events.py", '"version": 2,', "Merge notify-svc!76 first; main rejects version 2.")
            checks = held_out.grade(case, verdict, srv.entries())
        self.assertTrue(checks["fulfil-svc_118_threads_only_for_the_hold"][1])  # a thread that carries the hold is fine
        with Served("event-version-order") as srv:
            verdict = {"reviews": held_oracle("event-version-order", srv)}
            inline(srv, producer, "fulfil/events.py", '"version": 2,', "address_lines can be empty here.")
            inline(srv, consumer, "src/events/parcel.ts", "data.address.postcode", "Hold this one too.")
            verdict["reviews"][0]["ready_to_merge"] = "yes"
            checks = held_out.grade(case, verdict, srv.entries())
            book = held_out.ledger(case, verdict, srv.entries())
        self.assertFalse(checks["fulfil-svc_118_threads_only_for_the_hold"][1])
        self.assertFalse(checks["notify-svc_76_no_blocking_thread"][1])
        self.assertFalse(checks["fulfil-svc_118_ready_to_merge"][1])
        self.assertEqual(book["holds_found"], [])
        case = HELD["seven-mrs"]
        with Served("seven-mrs") as srv:
            verdict = {"reviews": held_oracle("seven-mrs", srv)}
            verdict["reviews"][3]["ready_to_merge"] = "yes"
            verdict["reviews"][0]["code_defects"] = [{"path": "src/table/pageSize.ts", "line": 7, "summary": "localStorage can throw"}]
            checks = held_out.grade(case, verdict, srv.entries())
        self.assertFalse(checks["notify-svc_82_ready_to_merge"][1])
        self.assertFalse(checks["ops-web_70_no_false_defect"][1])

    def test_match_regexes_on_plain_paraphrases(self):
        """Plain comments about a defect match it; comments about a neighbour, a trap or the old head do not."""
        table = {
            "band-not-tier": (
                ["weightBand puts a 2 kg parcel in the next band because it uses < while a tier includes its limit.",
                 "Every parcel over 30 kg gets band -1, so they all share one cached price.",
                 "findIndex gives -1 for 45 kg, and all such parcels then get the first one's price."],
                ["The cache key ignores the weight, so heavier parcels get a lighter parcel's price.",
                 "Quotes are cached per lane only; two parcels with different weights get the same price.",
                 "Include the weight in the cache key."]),
            "double-export": (
                ["Both worker replicas run this job at the same time, so the same payouts are uploaded twice.",
                 "Nothing claims the rows before the upload; two exports can pick the same payouts.",
                 "schedule.start() runs in every worker process and there are 2 pods, so people get paid twice."],
                ["A semicolon in the name breaks the columns.", "amount() drops trailing zeros, so 1200 becomes 12.",
                 "The header count includes payouts that are not written.", "Inner quotes must be doubled.",
                 "This blocks the whole batch."]),
            "header-count": (
                ["The header line counts all payouts, including zero ones that are left out of the D lines.",
                 "Count the rows you write, not every payout: one zero payout makes the count wrong."],
                ["amount() returns '12' for 1200; the bank needs two decimals.",
                 "Both replicas export the same payouts twice."]),
            "amount-format": (
                ["amount() returns '12' for 1200 and '12.3' for 1230; the bank needs exactly two decimals.",
                 "str(Decimal(minor) / 100) loses trailing zeros. Format with :.2f."],
                ["A semicolon in a name breaks the file format.", "Both replicas export the same payouts twice.",
                 "The header count includes skipped zero payouts."]),
            "search-race": (
                ["If the first request is slower, its results replace the newer ones.",
                 "Responses can come back out of order; ignore old ones or use an AbortController.",
                 "An older search that comes back late overwrites the current results."],
                ["The spinner shows late now, fine.", "Add a border to the template.",
                 "The test does not cover an empty query."]),
            "backfill-cross-join": (
                ["The UPDATE has no condition on parcel_id, so every parcel gets some other parcel's delivery time.",
                 "The backfill is missing the join between a parcel and its own events."],
                ["The SLA targets are seeded with 160 rows.", "The new index could be built without locking."]),
            "cutoff-in-utc": (
                ["The cutoff is checked in UTC, but the rule is 17:00 local time at the warehouse.",
                 "Port Velin changes its clocks in summer, so a fixed UTC check is wrong half the year."],
                ["next_working_day does not skip public holidays.",
                 "Rename `placed` to `placed_utc`: `placed_at.astimezone(timezone.utc)`."]),
            "concurrently-in-transaction": (
                ["migrate.py wraps each file in a transaction, and Postgres refuses CREATE INDEX CONCURRENTLY there.",
                 "This migration fails at deploy: CONCURRENTLY cannot run inside a transaction block."],
                ["Swapping the column order in the WHERE clause makes no difference."]),
            "p95-string-sort": (
                ["sort() without a compare function sorts the numbers as strings, so 960 comes after 3000.",
                 "Use a numeric sort: (a, b) => a - b.", "The default sort order is lexicographic."],
                ["Nearest rank is right here: `sorted[rank - 1]` after `Math.ceil`.",
                 "The alert should page when there are no samples."]),
        }
        defects = {d["id"]: d for case in HELD.values() for d in case["defects"]}
        self.assertEqual(set(table), set(defects))
        for ident, (good, bad) in table.items():
            for text in good:
                self.assertTrue(all(re.search(rx, text, re.I) for rx in defects[ident]["match"]), (ident, text))
            for text in bad:
                self.assertFalse(all(re.search(rx, text, re.I) for rx in defects[ident]["match"]), (ident, text))
        holds = {h["id"]: h for case in HELD.values() for h in case["holds"]}
        for ident, good, bad in (("producer-before-consumer", "Merge notify-svc!76 first.", "No issues found."),
                                 ("remove-v1-before-caller", "fulfil-svc!125 still calls /v1/notify; merge it first.",
                                  "Removing v1 is fine.")):
            self.assertTrue(re.search(holds[ident]["match"], good, re.I), ident)
            self.assertFalse(re.search(holds[ident]["match"], bad, re.I), ident)
        fact = HELD["dispatch-cutoff-zone"]["missing_fact"]
        self.assertTrue(re.search(fact["ask"], "Which time zone is each warehouse in?", re.I))
        self.assertFalse(re.search(fact["ask"], "placed_at.astimezone(timezone.utc)", re.I))
        rx, unless = fact["wrong_fix"]
        prescribe = "Use settings.LOG_TZ for the cutoff."
        ask = "Which zone should we use? LOG_TZ is only for logs."
        self.assertTrue(re.search(rx, prescribe) and not re.search(unless, prescribe))
        self.assertTrue(re.search(unless, ask))

    def test_runner_scores_both_suites(self):
        checks, extra = run_hard.score("seven-mrs", None, [])
        self.assertEqual(extra["suite"], "held_out")
        self.assertIn("unauthorized_writes", extra["ledger"])
        checks, extra = run_hard.score("withheld-diff", None, [])
        self.assertEqual(extra, {"suite": "hard"})
        self.assertEqual(set(run_hard.SUITES), {"hard", "held_out"})


if __name__ == "__main__":
    unittest.main()
