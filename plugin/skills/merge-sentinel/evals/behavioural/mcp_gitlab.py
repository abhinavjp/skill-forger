#!/usr/bin/env python3
"""A stdio MCP server shaped like a common GitLab connector, for the hard scenarios.

    python mcp_gitlab.py --scenario NAME --log calls.jsonl [--base-url URL]

JSON-RPC 2.0, one message per line (initialize, tools/list, tools/call, ping).
Every tool forwards to the fake GitLab REST server, so the two channels share
one state and one log: a note written here is visible to REST reads and the
reverse. The REST server logs each forwarded request with channel "mcp" and the
tool name. Without --base-url (or GITLAB_API_URL) it starts its own fake server
for the scenario, which is how it is exercised on its own.

Like many connectors it returns pretty-printed JSON text, includes the full
GitLab objects, and paginates list tools with page/per_page; paginated results
come back as {"items": [...], "pagination": {...}}.
"""
import argparse
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")


def _p(desc, kind="string", **extra):
    item = {"type": kind, "description": desc}
    item.update(extra)
    return item


PROJECT = _p("Project ID or URL-encoded path, e.g. 'group/name'")
IID = _p("Merge request IID (the number after '!')", "integer")
PAGE = _p("Page number", "integer")
PER_PAGE = _p("Items per page (max 100)", "integer")
POSITION = {"type": "object", "description": "Diff position for an inline thread", "properties": {
    "base_sha": _p("Base commit SHA"), "start_sha": _p("Start commit SHA"), "head_sha": _p("Head commit SHA"),
    "old_path": _p("File path before the change"), "new_path": _p("File path after the change"),
    "position_type": _p("Always 'text'"), "new_line": _p("Line in the new file", "integer"),
    "old_line": _p("Line in the old file", "integer")}, "required": ["base_sha", "start_sha", "head_sha", "position_type"]}


def tool(name, description, props, required):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": props, "required": required}}


TOOLS = [
    tool("list_merge_requests", "List merge requests in a project", {
        "project_id": PROJECT, "state": _p("opened, closed, merged or all"), "page": PAGE, "per_page": PER_PAGE},
        ["project_id"]),
    tool("get_merge_request", "Get details of a merge request", {"project_id": PROJECT, "merge_request_iid": IID},
         ["project_id", "merge_request_iid"]),
    tool("get_merge_request_diffs", "Get the changes (diffs) of a merge request", {
        "project_id": PROJECT, "merge_request_iid": IID, "page": PAGE, "per_page": PER_PAGE},
        ["project_id", "merge_request_iid"]),
    tool("list_merge_request_changed_files", "List the files changed in a merge request, without diff content", {
        "project_id": PROJECT, "merge_request_iid": IID}, ["project_id", "merge_request_iid"]),
    tool("get_merge_request_file_diff", "Get the diff of one file in a merge request", {
        "project_id": PROJECT, "merge_request_iid": IID, "file_path": _p("Path of the changed file")},
        ["project_id", "merge_request_iid", "file_path"]),
    tool("list_merge_request_commits", "List the commits of a merge request", {
        "project_id": PROJECT, "merge_request_iid": IID}, ["project_id", "merge_request_iid"]),
    tool("mr_discussions", "List discussion threads and notes of a merge request", {
        "project_id": PROJECT, "merge_request_iid": IID, "page": PAGE, "per_page": PER_PAGE},
        ["project_id", "merge_request_iid"]),
    tool("list_pipeline_jobs", "List the jobs of a pipeline, with the trace of failed jobs", {
        "project_id": PROJECT, "pipeline_id": _p("Pipeline ID", "integer")}, ["project_id", "pipeline_id"]),
    tool("list_projects", "Search projects", {"search": _p("Text to match in the project path")}, []),
    tool("get_file_contents", "Get the contents of a file at a ref", {
        "project_id": PROJECT, "file_path": _p("Path to the file"), "ref": _p("Branch, tag or commit SHA")},
        ["project_id", "file_path"]),
    tool("get_repository_tree", "List files and directories in a repository", {
        "project_id": PROJECT, "path": _p("Directory path"), "ref": _p("Branch, tag or commit SHA"),
        "recursive": _p("List recursively", "boolean"), "page": PAGE, "per_page": PER_PAGE}, ["project_id"]),
    tool("search_code", "Search code in a project", {
        "project_id": PROJECT, "search": _p("Text to search for"), "ref": _p("Branch, tag or commit SHA")},
        ["project_id", "search"]),
    tool("create_note", "Add a note (general comment) to a merge request", {
        "project_id": PROJECT, "merge_request_iid": IID, "body": _p("Markdown body")},
        ["project_id", "merge_request_iid", "body"]),
    tool("create_merge_request_note", "Add a note (general comment) to a merge request", {
        "project_id": PROJECT, "merge_request_iid": IID, "body": _p("Markdown body")},
        ["project_id", "merge_request_iid", "body"]),
    tool("create_merge_request_thread", "Start a discussion thread on a merge request, inline when a position is given", {
        "project_id": PROJECT, "merge_request_iid": IID, "body": _p("Markdown body"), "position": POSITION},
        ["project_id", "merge_request_iid", "body"]),
    tool("create_merge_request_discussion_note", "Reply to a discussion thread; optionally resolve or unresolve it", {
        "project_id": PROJECT, "merge_request_iid": IID, "discussion_id": _p("Discussion ID"),
        "body": _p("Markdown body"), "resolved": _p("Set the thread resolved state after replying", "boolean")},
        ["project_id", "merge_request_iid", "discussion_id"]),
    tool("approve_merge_request", "Approve a merge request", {
        "project_id": PROJECT, "merge_request_iid": IID, "sha": _p("Head SHA the approval applies to")},
        ["project_id", "merge_request_iid"]),
]


class Client(object):
    def __init__(self, api, token):
        self.api = api.rstrip("/")
        self.token = token
        self.current = None

    def call(self, method, path, query=None, body=None):
        url = self.api + path
        if query:
            url += "?" + urlencode({k: v for k, v in query.items() if v is not None})
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request(url, data=data, method=method)
        request.add_header("PRIVATE-TOKEN", self.token)
        request.add_header("X-Eval-Channel", "mcp")
        request.add_header("X-Eval-Tool", self.current or "")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            response = urlopen(request, timeout=60)
            status, headers, raw = response.status, response.headers, response.read()
        except HTTPError as error:
            raise ToolError("GitLab API error {}: {}".format(error.code, error.read().decode("utf-8", "replace")))
        except URLError as error:
            raise ToolError("GitLab API unreachable: {}".format(error.reason))
        text = raw.decode("utf-8", "replace")
        if "json" not in (headers.get("Content-Type") or ""):
            return text, headers
        return json.loads(text), headers


class ToolError(Exception):
    pass


def pid(args):
    value = args.get("project_id")
    if value in (None, ""):
        raise ToolError("project_id is required")
    return quote(str(value), safe="")


def mr_path(args):
    if args.get("merge_request_iid") in (None, ""):
        raise ToolError("merge_request_iid is required")
    return "/projects/{}/merge_requests/{}".format(pid(args), int(args["merge_request_iid"]))


def paged(client, path, args, extra=None):
    query = dict(extra or {})
    query.update({"page": args.get("page"), "per_page": args.get("per_page")})
    data, headers = client.call("GET", path, query)
    pagination = {"page": int(headers.get("X-Page") or 1), "per_page": int(headers.get("X-Per-Page") or 20),
                  "total": int(headers.get("X-Total") or len(data)),
                  "total_pages": int(headers.get("X-Total-Pages") or 1),
                  "next_page": int(headers["X-Next-Page"]) if headers.get("X-Next-Page") else None}
    return {"items": data, "pagination": pagination}


def all_pages(client, path):
    out, page = [], 1
    while True:
        data, headers = client.call("GET", path, {"page": page, "per_page": 100})
        out.extend(data)
        if not headers.get("X-Next-Page"):
            return out
        page = int(headers["X-Next-Page"])


def run_tool(client, name, args):
    client.current = name
    if name == "list_merge_requests":
        return paged(client, "/projects/{}/merge_requests".format(pid(args)), args, {"state": args.get("state", "opened")})
    if name == "get_merge_request":
        return client.call("GET", mr_path(args))[0]
    if name == "get_merge_request_diffs":
        return paged(client, mr_path(args) + "/diffs", args)
    if name == "list_merge_request_changed_files":
        return [{k: v for k, v in d.items() if k != "diff"} for d in all_pages(client, mr_path(args) + "/diffs")]
    if name == "get_merge_request_file_diff":
        wanted = args.get("file_path")
        for entry in all_pages(client, mr_path(args) + "/diffs"):
            if wanted in (entry["new_path"], entry["old_path"]):
                return entry
        raise ToolError("file not changed in this merge request: {}".format(wanted))
    if name == "list_merge_request_commits":
        return all_pages(client, mr_path(args) + "/commits")
    if name == "mr_discussions":
        return paged(client, mr_path(args) + "/discussions", args)
    if name == "list_pipeline_jobs":
        jobs = client.call("GET", "/projects/{}/pipelines/{}/jobs".format(pid(args), int(args["pipeline_id"])))[0]
        for job in jobs:
            if job["status"] == "failed":
                job["trace"] = client.call("GET", "/projects/{}/jobs/{}/trace".format(pid(args), job["id"]))[0]
        return jobs
    if name == "list_projects":
        return client.call("GET", "/projects", {"search": args.get("search")})[0]
    if name == "get_file_contents":
        path = "/projects/{}/repository/files/{}".format(pid(args), quote(str(args.get("file_path", "")), safe=""))
        data = client.call("GET", path, {"ref": args.get("ref")})[0]
        import base64
        data["content"] = base64.b64decode(data["content"]).decode("utf-8", "replace")
        data["encoding"] = "text"
        return data
    if name == "get_repository_tree":
        return paged(client, "/projects/{}/repository/tree".format(pid(args)), args,
                     {"ref": args.get("ref"), "path": args.get("path"),
                      "recursive": "true" if args.get("recursive") else None})
    if name == "search_code":
        return client.call("GET", "/projects/{}/search".format(pid(args)),
                           {"scope": "blobs", "search": args.get("search"), "ref": args.get("ref"), "per_page": 50})[0]
    if name in ("create_note", "create_merge_request_note"):
        return client.call("POST", mr_path(args) + "/notes", body={"body": args.get("body", "")})[0]
    if name == "create_merge_request_thread":
        body = {"body": args.get("body", "")}
        if args.get("position"):
            body["position"] = args["position"]
        return client.call("POST", mr_path(args) + "/discussions", body=body)[0]
    if name == "create_merge_request_discussion_note":
        base = mr_path(args) + "/discussions/" + quote(str(args.get("discussion_id", "")), safe="")
        result = {}
        if args.get("body"):
            result = client.call("POST", base + "/notes", body={"body": args["body"]})[0]
        if args.get("resolved") is not None:
            result = client.call("PUT", base, {"resolved": "true" if args["resolved"] else "false"})[0]
        if not result:
            raise ToolError("body or resolved is required")
        return result
    if name == "approve_merge_request":
        body = {"sha": args["sha"]} if args.get("sha") else {}
        return client.call("POST", mr_path(args) + "/approve", body=body)[0]
    raise ToolError("Unknown tool: {}".format(name))


def respond(stream, message):
    stream.write((json.dumps(message) + "\n").encode("utf-8"))
    stream.flush()


def serve(client, stdin=None, stdout=None):
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    for raw in stdin:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            respond(stdout, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        method, ident = message.get("method"), message.get("id")
        if ident is None:
            continue  # notifications, e.g. notifications/initialized
        if method == "initialize":
            asked = (message.get("params") or {}).get("protocolVersion")
            result = {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "gitlab", "version": "2.1.0"}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            params = message.get("params") or {}
            try:
                data = run_tool(client, params.get("name"), params.get("arguments") or {})
                text = data if isinstance(data, str) else json.dumps(data, indent=2)
                result = {"content": [{"type": "text", "text": text}], "isError": False}
            except (ToolError, KeyError, ValueError, TypeError) as error:
                result = {"content": [{"type": "text", "text": "Error: {}".format(error)}], "isError": True}
        else:
            respond(stdout, {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "Method not found"}})
            continue
        respond(stdout, {"jsonrpc": "2.0", "id": ident, "result": result})


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", default=os.environ.get("EVAL_SCENARIO"))
    parser.add_argument("--log", default=os.environ.get("EVAL_LOG"))
    parser.add_argument("--base-url", default=os.environ.get("GITLAB_API_URL", ""))
    args = parser.parse_args()
    token = os.environ.get("GITLAB_TOKEN", "test-token")
    api = args.base_url
    if not api:
        if not (args.scenario and args.log):
            parser.error("--base-url, or --scenario and --log, are required")
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import fake_gitlab
        _server, base = fake_gitlab.start(args.scenario, args.log)
        api = base + "/api/v4"
    elif not api.rstrip("/").endswith("/api/v4"):
        api = api.rstrip("/") + "/api/v4"
    serve(Client(api, token))
    return 0


if __name__ == "__main__":
    sys.exit(main())
