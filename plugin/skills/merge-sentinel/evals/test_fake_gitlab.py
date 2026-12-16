"""Tests for the hard-scenario harness: fake GitLab REST server, MCP server and graders.

Free and offline: no model is called. The oracle answers below exist only to
prove each grader can be satisfied; they are never shown to a reviewer.
"""
import json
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


if __name__ == "__main__":
    unittest.main()
