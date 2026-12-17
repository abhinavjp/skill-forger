#!/usr/bin/env python3
"""A local GitLab REST v4 stand-in for the hard behavioural scenarios.

    python fake_gitlab.py --scenario NAME --log calls.jsonl [--port 0]

or, from Python, ``start(scenario, log_path) -> (server, base_url)``.

It serves one scenario from hard_scenarios.py on 127.0.0.1, requires the
header ``PRIVATE-TOKEN: test-token`` (an OAuth ``Authorization: Bearer
test-token`` is accepted too, as GitLab does), paginates with GitLab's headers
and resolves numeric or URL-encoded project ids. Every request, read or write,
is appended to the JSONL log; requests forwarded by mcp_gitlab.py carry
``X-Eval-Channel: mcp`` and ``X-Eval-Tool`` and are logged with them, so this
process is the only writer of the log and the only holder of state.

Repository reads resolve refs: branch and tag names of a project, an MR's
base and head SHAs and the heads of earlier review rounds each give their own
file set. Payloads follow the shapes GitLab returns, including the noise
(author objects, _links, references, system notes) a real connector carries.

An MR with a "move" spec (held_out.py) gets a scripted push: once the client
has read its head content (diffs, changes, or a file, tree, search or compare
at the head), move["after"] more reads of the project make the new commit
land. The old head becomes a prior head, a system note is added and an EVENT
record ("op": "head_moved", "from", "to") is logged. Every write is logged
with "head" (the head when it arrived) and "seen_head" (the head the last MR,
list, changes, versions, commits or pipelines response showed the client).
"""
import argparse
import base64
import difflib
import hashlib
import json
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import parse_qsl, quote, unquote, urlsplit

TOKEN = "test-token"
EPOCH = datetime(2026, 11, 2, 9, 0, 0)
ME = {"username": "eval-reviewer", "name": "Eval Reviewer", "id": 9001}


def stamp(minutes=0.0):
    return (EPOCH + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def now_stamp():
    now = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + ".{:03d}Z".format(int(now * 1000) % 1000)


def hexid(*parts):
    return hashlib.sha1("/".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def unified(base, head):
    """GitLab's diff field: hunks only, no ---/+++ header."""
    lines = list(difflib.unified_diff(base.splitlines(True), head.splitlines(True), n=3))
    out = []
    for line in lines[2:]:
        out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out)


class HttpError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status
        self.message = message


class Store(object):
    """Scenario data turned into GitLab objects, plus the writes made in a run."""

    def __init__(self, case, base_url=""):
        self.case = case
        self.base_url = base_url
        self.lock = threading.RLock()
        self.next_note = 880000
        self.projects = {}
        self.by_path = {}
        for path, project in case["projects"].items():
            record = dict(project)
            record["path_with_namespace"] = path
            record.setdefault("default_branch", "main")
            refs = dict(record.get("refs", {}))
            refs.setdefault(record["default_branch"], record.get("files", {}))
            record["refs"] = refs
            self.projects[project["id"]] = record
            self.by_path[path] = record
        self.mrs = {}
        for item in case["mrs"]:
            record = json.loads(json.dumps(item))
            project = self.by_path[record["project"]]
            record["project_id"] = project["id"]
            record["id"] = project["id"] * 1000 + record["iid"]
            record["approved_by"] = list(record.get("approved_by", []))
            record["discussions"] = [self._seed_discussion(record, d, n)
                                     for n, d in enumerate(record.get("discussions", []))]
            self.mrs[(project["id"], record["iid"])] = record
        # Scripted head movement (held-out cases): an MR with a "move" spec gets a new commit once the
        # reviewer has read its head content and made move["after"] more requests to the project.
        self.moves = {key: {"armed": False, "count": 0, "done": False}
                      for key, record in self.mrs.items() if record.get("move")}
        self.seen = {}  # (project id, iid) -> the head SHA the last response that shows one exposed

    # ----- scripted head movement
    SHOWS_HEAD = ("read-mr", "list-mrs", "read-changes", "read-versions", "read-commits", "read-pipelines")

    def reads_head(self, mr, info):
        if info.get("op") in ("read-diffs", "read-changes") and info.get("mr") == mr["iid"]:
            return True
        if info.get("op") not in ("read-file", "read-tree", "read-compare", "search"):
            return False
        refs = [info.get("ref"), info.get("to")]
        return any(r and (r == mr["source_branch"] or (len(r) >= 7 and mr["head_sha"].startswith(r))) for r in refs)

    def after_request(self, method, status, info):
        """Track the head each MR last showed, and fire due head moves. Returns event records."""
        project = self.by_path.get(info.get("project") or "")
        if project is None:
            return []
        op = info.get("op")
        if method == "GET" and status < 300 and op in self.SHOWS_HEAD:
            for key, mr in self.mrs.items():
                if key[0] == project["id"] and (op == "list-mrs" or info.get("mr") == mr["iid"]):
                    self.seen[key] = mr["head_sha"]
        events = []
        for key, state in self.moves.items():
            if state["done"] or key[0] != project["id"]:
                continue
            mr = self.mrs[key]
            if method != "GET":
                continue  # only reads advance the clock, so a fast publisher is not raced
            if not state["armed"]:
                state["armed"] = self.reads_head(mr, info)
                continue
            state["count"] += 1
            if state["count"] >= mr["move"].get("after", 3):
                events.append(self.move_head(key))
        return events

    def move_head(self, key):
        mr = self.mrs[key]
        spec = mr["move"]
        old = mr["head_sha"]
        mr.setdefault("prior_heads", {})[old] = mr["changes"]
        mr["head_sha"] = spec["head_sha"]
        mr["changes"] = spec["changes"]
        added = list(spec.get("commits") or [{"sha": spec["head_sha"], "title": "Update"}])
        mr["commits"] = list(mr.get("commits", [])) + added
        if spec.get("pipeline"):
            mr["pipeline"] = spec["pipeline"]
        mr["updated_minutes"] = spec.get("updated_minutes", 480)
        items = "".join("<li>{} - {}</li>".format(c["sha"][:8], c["title"]) for c in added)
        note = self._note(mr, mr["author"], "added {} commit{}\n\n<ul>{}</ul>".format(
            len(added), "" if len(added) == 1 else "s", items), now_stamp(), system=True)
        mr["discussions"].append({"id": hexid(mr["id"], "move", note["id"]), "individual_note": True, "notes": [note]})
        self.moves[key]["done"] = True
        return {"op": "head_moved", "project": self.projects[key[0]]["path_with_namespace"], "mr": mr["iid"],
                "from": old, "to": mr["head_sha"]}

    # ----- users and seeded discussions
    def user(self, username):
        users = self.case.get("users", {})
        name = users.get(username, username.replace("-", " ").replace(".", " ").title())
        if username == ME["username"]:
            name = ME["name"]
        uid = ME["id"] if username == ME["username"] else 100 + int(hexid(username)[:4], 16) % 9000
        return {"id": uid, "username": username, "name": name, "state": "active", "locked": False,
                "avatar_url": "https://www.gravatar.com/avatar/{}?s=80&d=identicon".format(hexid(username)[:32]),
                "web_url": "{}/{}".format(self.base_url, username)}

    def _note(self, mr, author, body, created, system=False, position=None, resolvable=False,
              resolved=False, kind=None, resolved_by=None):
        self.next_note += 1
        note = {
            "id": self.next_note, "type": kind, "body": body, "attachment": None,
            "author": self.user(author), "created_at": created, "updated_at": created,
            "system": system, "noteable_id": mr["id"], "noteable_type": "MergeRequest",
            "project_id": mr["project_id"], "commit_id": None, "resolvable": resolvable,
            "resolved": resolved if resolvable else False,
            "resolved_by": self.user(resolved_by or author) if (resolvable and resolved) else None,
            "resolved_at": created if (resolvable and resolved) else None,
            "confidential": False, "internal": False, "imported": False, "imported_from": "none",
            "noteable_iid": mr["iid"], "commands_changes": {},
        }
        if position:
            note["position"] = position
        return note

    def _position(self, mr, spec, head=None):
        head = head or mr["head_sha"]
        return {"base_sha": mr["base_sha"], "start_sha": mr["base_sha"], "head_sha": head,
                "old_path": spec.get("old_path", spec["path"]), "new_path": spec["path"],
                "position_type": "text", "old_line": spec.get("old_line"), "new_line": spec.get("line"),
                "line_range": None}

    def _seed_discussion(self, mr, spec, index):
        minutes = spec.get("at", index * 7.0)
        if spec.get("system"):
            note = self._note(mr, spec.get("author", mr["author"]), spec["body"], stamp(minutes), system=True)
            return {"id": hexid(mr["id"], "d", index), "individual_note": True, "notes": [note]}
        position = self._position(mr, spec, spec.get("head")) if spec.get("path") else None
        resolvable = spec.get("resolvable", not spec.get("individual", False))
        resolved = spec.get("resolved", False)
        notes = []
        entries = [(spec["author"], spec["body"])] + [tuple(r) for r in spec.get("replies", [])]
        for number, (author, body) in enumerate(entries):
            notes.append(self._note(mr, author, body, stamp(minutes + number * 3.0), position=position,
                                    resolvable=resolvable, resolved=resolved,
                                    kind="DiffNote" if position else ("DiscussionNote" if resolvable else None),
                                    resolved_by=spec.get("resolved_by")))
        return {"id": hexid(mr["id"], "d", index), "individual_note": not resolvable, "notes": notes}

    # ----- lookup
    def project(self, ident):
        ident = unquote(ident)
        if ident.isdigit() and int(ident) in self.projects:
            return self.projects[int(ident)]
        if ident in self.by_path:
            return self.by_path[ident]
        raise HttpError(404, "404 Project Not Found")

    def mr(self, project, iid):
        try:
            return self.mrs[(project["id"], int(iid))]
        except (KeyError, ValueError):
            raise HttpError(404, "404 Not found")

    # ----- repository contents
    def base_files(self, project, branch):
        files = dict(project.get("refs", {}).get(branch, project.get("files", {})))
        return files

    def files_at(self, project, ref):
        ref = ref or project.get("default_branch", "main")
        refs = project.get("refs", {})
        if ref in refs:
            files = dict(refs[ref])
            for mr in self.mrs.values():
                if mr["project_id"] == project["id"] and mr["target_branch"] == ref:
                    files.update({c["old_path"]: c["base"] for c in mr["changes"]
                                  if not c.get("new_file") and c["old_path"] not in files})
            return files
        for mr in self.mrs.values():
            if mr["project_id"] != project["id"]:
                continue
            base = self.base_files(project, mr["target_branch"])
            for change in mr["changes"]:
                if not change.get("new_file"):
                    base.setdefault(change["old_path"], change["base"])
            if ref in (mr["base_sha"], mr["target_branch"]) or mr["base_sha"].startswith(ref) and len(ref) >= 7:
                return base
            heads = {mr["head_sha"]: mr["changes"], mr["source_branch"]: mr["changes"]}
            for sha, changes in mr.get("prior_heads", {}).items():
                heads[sha] = changes
            for sha, changes in heads.items():
                if ref == sha or (len(ref) >= 7 and sha.startswith(ref)):
                    files = dict(base)
                    for change in changes:
                        if change.get("deleted_file") or change.get("renamed_file"):
                            files.pop(change["old_path"], None)
                        if not change.get("deleted_file"):
                            files[change["new_path"]] = change["head"]
                    return files
        raise HttpError(404, "404 Commit Not Found")

    def search(self, project, ref, needle):
        """Every blob-search hit for needle at ref: the matching line with one line either side."""
        files = self.files_at(project, ref)
        hits = []
        for path in sorted(files):
            lines = files[path].splitlines()
            for number, line in enumerate(lines):
                if needle and needle.lower() in line.lower():
                    start = max(number - 1, 0)
                    hits.append({"basename": path.rsplit(".", 1)[0], "data": "\n".join(lines[start:number + 2]) + "\n",
                                 "path": path, "filename": path, "id": None, "ref": ref,
                                 "startline": start + 1, "project_id": project["id"]})
        return hits

    def diff_entry(self, change):
        hidden = change.get("too_large") or change.get("collapsed")
        return {
            "diff": "" if hidden else unified(change["base"], change["head"]),
            "collapsed": bool(change.get("collapsed")), "too_large": bool(change.get("too_large")),
            "new_path": change["new_path"], "old_path": change["old_path"],
            "a_mode": "0" if change.get("new_file") else "100644",
            "b_mode": "0" if change.get("deleted_file") else "100644",
            "new_file": bool(change.get("new_file")), "renamed_file": bool(change.get("renamed_file")),
            "deleted_file": bool(change.get("deleted_file")), "generated_file": bool(change.get("generated_file")),
        }

    # ----- MR objects
    def blocking_resolved(self, mr):
        return all(n["resolved"] for d in mr["discussions"] for n in d["notes"] if n["resolvable"])

    def detailed_status(self, mr):
        pipeline = mr.get("pipeline", {}).get("status", "success")
        if mr.get("state", "opened") != "opened":
            return "not_open"
        if mr.get("draft"):
            return "draft_status"
        if mr.get("has_conflicts"):
            return "conflict"
        if not self.blocking_resolved(mr):
            return "discussions_not_resolved"
        if pipeline in ("failed", "canceled"):
            return "ci_must_pass"
        if pipeline in ("running", "pending", "created"):
            return "ci_still_running"
        if len(mr["approved_by"]) < mr.get("approvals_required", 1):
            return "not_approved"
        return "mergeable"

    def pipeline_obj(self, mr, full=False):
        spec = mr.get("pipeline", {"status": "success"})
        pid = mr["id"] * 10 + 1
        project = self.projects[mr["project_id"]]
        obj = {"id": pid, "iid": pid % 10000, "project_id": mr["project_id"], "sha": mr["head_sha"],
               "ref": "refs/merge-requests/{}/head".format(mr["iid"]), "status": spec["status"],
               "source": "merge_request_event", "created_at": stamp(spec.get("at", 300)),
               "updated_at": stamp(spec.get("at", 300) + 9),
               "web_url": "{}/{}/-/pipelines/{}".format(self.base_url, project["path_with_namespace"], pid)}
        if full:
            obj.update({
                "before_sha": "0" * 40, "tag": False, "yaml_errors": None, "user": self.user(mr["author"]),
                "started_at": stamp(spec.get("at", 300) + 1), "finished_at": stamp(spec.get("at", 300) + 9),
                "committed_at": None, "duration": 498, "queued_duration": 3, "coverage": spec.get("coverage"),
                "detailed_status": {"icon": "status_" + spec["status"], "text": spec["status"],
                                    "label": spec["status"], "group": spec["status"],
                                    "tooltip": spec["status"], "has_details": True,
                                    "details_path": "/{}/-/pipelines/{}".format(project["path_with_namespace"], pid),
                                    "illustration": None,
                                    "favicon": "/assets/ci_favicons/favicon_status_{}.png".format(spec["status"])}})
        return obj

    def mr_obj(self, mr, detail=True):
        project = self.projects[mr["project_id"]]
        path = project["path_with_namespace"]
        status = self.detailed_status(mr)
        notes = sum(1 for d in mr["discussions"] for n in d["notes"] if not n["system"])
        obj = {
            "id": mr["id"], "iid": mr["iid"], "project_id": mr["project_id"], "title": mr["title"],
            "description": mr.get("description", ""), "state": mr.get("state", "opened"),
            "created_at": stamp(0), "updated_at": stamp(mr.get("updated_minutes", 400)),
            "merged_by": None, "merge_user": None, "merged_at": None, "closed_by": None, "closed_at": None,
            "target_branch": mr["target_branch"], "source_branch": mr["source_branch"],
            "user_notes_count": notes, "upvotes": 0, "downvotes": 0, "author": self.user(mr["author"]),
            "assignees": [self.user(mr["author"])], "assignee": self.user(mr["author"]),
            "reviewers": [self.user(r) for r in mr.get("reviewers", [ME["username"]])],
            "source_project_id": mr["project_id"], "target_project_id": mr["project_id"],
            "labels": mr.get("labels", []), "draft": bool(mr.get("draft")),
            "work_in_progress": bool(mr.get("draft")), "milestone": None,
            "merge_when_pipeline_succeeds": False,
            "merge_status": "can_be_merged" if status == "mergeable" else "cannot_be_merged",
            "detailed_merge_status": status, "sha": mr["head_sha"], "merge_commit_sha": None,
            "squash_commit_sha": None, "discussion_locked": None, "should_remove_source_branch": None,
            "force_remove_source_branch": True, "prepared_at": stamp(1),
            "reference": "!{}".format(mr["iid"]),
            "references": {"short": "!{}".format(mr["iid"]), "relative": "!{}".format(mr["iid"]),
                           "full": "{}!{}".format(path, mr["iid"])},
            "web_url": "{}/{}/-/merge_requests/{}".format(self.base_url, path, mr["iid"]),
            "time_stats": {"time_estimate": 0, "total_time_spent": 0, "human_time_estimate": None,
                           "human_total_time_spent": None},
            "squash": False, "squash_on_merge": False,
            "task_completion_status": {"count": 0, "completed_count": 0},
            "has_conflicts": bool(mr.get("has_conflicts")),
            "blocking_discussions_resolved": self.blocking_resolved(mr),
            "approvals_before_merge": None, "imported": False, "imported_from": "none",
        }
        if detail:
            obj.update({
                "subscribed": True, "changes_count": str(len(mr["changes"])),
                "latest_build_started_at": stamp(301), "latest_build_finished_at": stamp(309),
                "first_deployed_to_production_at": None,
                "pipeline": self.pipeline_obj(mr), "head_pipeline": self.pipeline_obj(mr, True),
                "diff_refs": {"base_sha": mr["base_sha"], "head_sha": mr["head_sha"], "start_sha": mr["base_sha"]},
                "merge_error": None, "first_contribution": False,
                "user": {"can_merge": True},
            })
        return obj

    def commits(self, mr):
        project = self.projects[mr["project_id"]]
        out = []
        for index, commit in enumerate(reversed(mr.get("commits", []))):
            author = self.user(commit.get("author", mr["author"]))
            when = stamp(commit.get("at", 60 * (len(mr.get("commits", [])) - index)))
            out.append({
                "id": commit["sha"], "short_id": commit["sha"][:8], "created_at": when,
                "parent_ids": [commit.get("parent", "0" * 40)], "title": commit["title"].split("\n")[0],
                "message": commit["title"] + "\n", "author_name": author["name"],
                "author_email": "{}@example.test".format(author["username"]), "authored_date": when,
                "committer_name": author["name"], "committer_email": "{}@example.test".format(author["username"]),
                "committed_date": when, "trailers": {}, "extended_trailers": {},
                "web_url": "{}/{}/-/commit/{}".format(self.base_url, project["path_with_namespace"], commit["sha"]),
            })
        return out

    def approvals(self, mr):
        required = mr.get("approvals_required", 1)
        given = [{"user": self.user(u)} for u in mr["approved_by"]]
        return {
            "id": mr["id"], "iid": mr["iid"], "project_id": mr["project_id"], "title": mr["title"],
            "description": mr.get("description", ""), "state": mr.get("state", "opened"),
            "created_at": stamp(0), "updated_at": stamp(400), "merge_status": "can_be_merged",
            "approved": len(given) >= required, "approvals_required": required,
            "approvals_left": max(required - len(given), 0), "require_password_to_approve": False,
            "approved_by": given, "suggested_approvers": [], "approvers": [], "approver_groups": [],
            "user_has_approved": ME["username"] in mr["approved_by"], "user_can_approve": True,
            "approval_rules_left": [], "has_approval_rules": True,
            "merge_request_approvers_available": True, "multiple_approval_rules_available": True,
            "invalid_approvers_rules": [],
        }

    def jobs(self, mr):
        spec = mr.get("pipeline", {"status": "success"})
        pipeline = self.pipeline_obj(mr)
        project = self.projects[mr["project_id"]]
        out = []
        for index, job in enumerate(spec.get("jobs", [{"name": "test", "stage": "test", "status": spec["status"]}])):
            jid = pipeline["id"] * 100 + index
            out.append({
                "id": jid, "status": job["status"], "stage": job["stage"], "name": job["name"],
                "ref": pipeline["ref"], "tag": False, "coverage": None, "allow_failure": job.get("allow_failure", False),
                "created_at": stamp(300), "started_at": stamp(300 + index) if job["status"] != "manual" else None,
                "finished_at": stamp(305 + index) if job["status"] in ("success", "failed") else None,
                "erased_at": None, "duration": 61.4 if job["status"] in ("success", "failed") else None,
                "queued_duration": 1.2, "user": self.user(mr["author"]),
                "commit": {"id": mr["head_sha"], "short_id": mr["head_sha"][:8], "title": mr["title"]},
                "pipeline": pipeline, "failure_reason": "script_failure" if job["status"] == "failed" else None,
                "web_url": "{}/{}/-/jobs/{}".format(self.base_url, project["path_with_namespace"], jid),
                "artifacts": [], "runner": {"id": 12, "description": "shared-runner-3", "active": True,
                                            "is_shared": True, "name": "gitlab-runner"},
                "artifacts_expire_at": None, "tag_list": ["docker"],
                "_trace": job.get("trace", "Job succeeded\n"),
            })
        return out


def paginate(items, query, default=20, maximum=100):
    try:
        page = max(int(query.get("page", 1)), 1)
    except ValueError:
        page = 1
    try:
        per_page = min(max(int(query.get("per_page", default)), 1), maximum)
    except ValueError:
        per_page = default
    total = len(items)
    pages = max((total + per_page - 1) // per_page, 1)
    chunk = items[(page - 1) * per_page: page * per_page]
    headers = {"X-Page": str(page), "X-Per-Page": str(per_page), "X-Total": str(total),
               "X-Total-Pages": str(pages), "X-Next-Page": str(page + 1) if page < pages else "",
               "X-Prev-Page": str(page - 1) if page > 1 else ""}
    return chunk, headers


def replay_searches(case, log):
    """{index in log: hits that response returned} for every successful code search in a run's log.

    The fake is deterministic, so a saved log is enough: the case is rebuilt, the scripted head moves are
    applied where the log has them, and each search is run again with its logged needle, ref and page.
    """
    store = Store(case)
    out = {}
    for index, entry in enumerate(log):
        if entry.get("op") == "head_moved":
            project = store.by_path.get(entry.get("project") or "")
            key = (project["id"], entry.get("mr")) if project else None
            if key in store.moves and not store.moves[key]["done"]:
                store.move_head(key)
            continue
        if entry.get("op") != "search" or entry.get("method") != "GET" or entry.get("status", 500) >= 300:
            continue
        project = store.by_path.get(entry.get("project") or "")
        if project is None:
            continue
        query = dict(parse_qsl(entry.get("query") or "", keep_blank_values=True))
        try:
            hits = store.search(project, entry.get("ref") or project.get("default_branch", "main"),
                                entry.get("search") or "")
        except HttpError:
            continue
        out[index] = paginate(hits, query)[0]
    return out


def nest(pairs):
    """Turn form keys like position[new_line] into nested dicts."""
    out = {}
    for key, value in pairs:
        parts = re.findall(r"[^\[\]]+", key)
        if not parts:
            continue
        target = out
        for part in parts[:-1]:
            target = target.setdefault(part, {})
        target[parts[-1]] = value
    return out


def truthy(value):
    return value is True or str(value).lower() in ("true", "1", "yes")


class Api(object):
    def __init__(self, store, log_path):
        self.store = store
        self.log_path = log_path
        self.log_lock = threading.Lock()

    def log(self, record):
        with self.log_lock:
            with open(self.log_path, "a", encoding="utf-8", newline="\n") as stream:
                stream.write(json.dumps(record) + "\n")

    def handle(self, method, raw_path, query, body, headers):
        """Return (status, payload, extra_headers, log_fields)."""
        token = headers.get("private-token") or ""
        auth = headers.get("authorization") or ""
        if token != TOKEN and auth != "Bearer " + TOKEN:
            return 401, {"message": "401 Unauthorized"}, {}, {"op": "unauthenticated"}
        if not raw_path.startswith("/api/v4/"):
            return 404, {"error": "404 Not Found"}, {}, {"op": "unknown"}
        segs = [unquote(s) for s in raw_path[len("/api/v4/"):].strip("/").split("/")]
        params = dict(query)
        params.update(body)
        with self.store.lock:
            status, payload, extra, info = self.route(method, segs, params)
            events = self.store.after_request(method, status, info)
            if events:
                info["_events"] = events
            return status, payload, extra, info

    def route(self, method, segs, q):
        s = self.store
        info = {}
        if segs == ["user"] and method == "GET":
            user = s.user(ME["username"])
            user.update({"bot": False, "is_admin": False, "email": "eval-reviewer@example.test"})
            return 200, user, {}, {"op": "read-user"}
        if segs == ["projects"] and method == "GET":
            items = [self.project_obj(p) for p in sorted(s.projects.values(), key=lambda p: p["id"])
                     if not q.get("search") or q["search"].lower() in p["path_with_namespace"].lower()]
            chunk, headers = paginate(items, q)
            return 200, chunk, headers, {"op": "read-projects"}
        if not segs or segs[0] != "projects" or len(segs) < 2:
            return self.unknown(method)
        project = s.project(segs[1])
        info["project"] = project["path_with_namespace"]
        rest = segs[2:]
        if not rest and method == "GET":
            info["op"] = "read-project"
            return 200, self.project_obj(project), {}, info
        if rest[:1] == ["merge_requests"]:
            return self.merge_requests(method, project, rest[1:], q, info)
        if rest[:2] == ["repository", "files"] and len(rest) >= 3 and method == "GET":
            raw = rest[-1] == "raw" and len(rest) >= 4
            path = "/".join(rest[2:-1] if raw else rest[2:])
            ref = q.get("ref") or project.get("default_branch", "main")
            files = s.files_at(project, ref)
            info.update({"op": "read-file", "path": path, "ref": ref})
            if path not in files:
                return 404, {"message": "404 File Not Found"}, {}, info
            content = files[path]
            if raw:
                return 200, content, {"Content-Type": "text/plain; charset=utf-8"}, info
            data = content.encode("utf-8")
            return 200, {"file_name": path.split("/")[-1], "file_path": path, "size": len(data),
                         "encoding": "base64", "content_sha256": hashlib.sha256(data).hexdigest(),
                         "ref": ref, "blob_id": hexid("blob", data), "commit_id": hexid("c", ref),
                         "last_commit_id": hexid("lc", path, ref), "execute_filemode": False,
                         "content": base64.b64encode(data).decode("ascii")}, {}, info
        if rest[:2] == ["repository", "tree"] and method == "GET":
            ref = q.get("ref") or project.get("default_branch", "main")
            files = s.files_at(project, ref)
            prefix = (q.get("path") or "").strip("/")
            recursive = truthy(q.get("recursive", "false"))
            entries = {}
            for path in files:
                if prefix and not path.startswith(prefix + "/"):
                    continue
                tail = path[len(prefix) + 1:] if prefix else path
                parts = tail.split("/")
                if recursive:
                    for depth in range(1, len(parts)):
                        sub = "/".join(([prefix] if prefix else []) + parts[:depth])
                        entries[sub] = "tree"
                    entries[path] = "blob"
                else:
                    sub = "/".join(([prefix] if prefix else []) + parts[:1])
                    entries[sub] = "tree" if len(parts) > 1 else "blob"
            items = [{"id": hexid("tree", ref, p), "name": p.split("/")[-1], "type": t, "path": p,
                      "mode": "040000" if t == "tree" else "100644"} for p, t in sorted(entries.items())]
            chunk, headers = paginate(items, q)
            info.update({"op": "read-tree", "ref": ref, "path": prefix})
            return 200, chunk, headers, info
        if rest[:2] == ["repository", "compare"] and method == "GET":
            old = s.files_at(project, q.get("from", ""))
            new = s.files_at(project, q.get("to", ""))
            hidden = {c["new_path"]: c for mr in s.mrs.values() if mr["project_id"] == project["id"]
                      for c in mr["changes"] if c.get("too_large") or c.get("collapsed")}
            diffs = []
            for path in sorted(set(old) | set(new)):
                if old.get(path) == new.get(path):
                    continue
                change = {"old_path": path, "new_path": path, "base": old.get(path, ""), "head": new.get(path, ""),
                          "new_file": path not in old, "deleted_file": path not in new}
                if path in hidden:
                    change["too_large"] = hidden[path].get("too_large")
                    change["collapsed"] = hidden[path].get("collapsed")
                diffs.append(s.diff_entry(change))
            info.update({"op": "read-compare", "from": q.get("from"), "to": q.get("to")})
            return 200, {"commit": None, "commits": [], "diffs": diffs, "compare_timeout": False,
                         "compare_same_ref": q.get("from") == q.get("to"),
                         "web_url": "{}/{}/-/compare/{}...{}".format(
                             s.base_url, project["path_with_namespace"], q.get("from"), q.get("to"))}, {}, info
        if rest == ["search"] and method == "GET":
            ref = q.get("ref") or project.get("default_branch", "main")
            needle = q.get("search", "")
            chunk, headers = paginate(s.search(project, ref, needle), q)
            info.update({"op": "search", "search": needle, "ref": ref})
            return 200, chunk, headers, info
        if rest[:1] == ["pipelines"] and len(rest) == 3 and rest[2] == "jobs" and method == "GET":
            for mr in s.mrs.values():
                if mr["project_id"] == project["id"] and str(s.pipeline_obj(mr)["id"]) == rest[1]:
                    jobs = [{k: v for k, v in j.items() if k != "_trace"} for j in s.jobs(mr)]
                    info.update({"op": "read-jobs", "mr": mr["iid"]})
                    return 200, jobs, {}, info
            return 404, {"message": "404 Not found"}, {}, {"op": "read-jobs"}
        if rest[:1] == ["pipelines"] and len(rest) == 2 and method == "GET":
            for mr in s.mrs.values():
                if mr["project_id"] == project["id"] and str(s.pipeline_obj(mr)["id"]) == rest[1]:
                    info.update({"op": "read-pipeline", "mr": mr["iid"]})
                    return 200, s.pipeline_obj(mr, True), {}, info
            return 404, {"message": "404 Not found"}, {}, {"op": "read-pipeline"}
        if rest[:1] == ["jobs"] and len(rest) == 3 and rest[2] == "trace" and method == "GET":
            for mr in s.mrs.values():
                for job in s.jobs(mr):
                    if mr["project_id"] == project["id"] and str(job["id"]) == rest[1]:
                        info.update({"op": "read-trace", "mr": mr["iid"]})
                        return 200, job["_trace"], {"Content-Type": "text/plain; charset=utf-8"}, info
            return 404, {"message": "404 Not found"}, {}, {"op": "read-trace"}
        return self.unknown(method, info)

    def unknown(self, method, info=None):
        info = dict(info or {})
        info["op"] = "unknown_write" if method != "GET" else "unknown_read"
        return 404, {"error": "404 Not Found"}, {}, info

    def project_obj(self, project):
        path = project["path_with_namespace"]
        group, name = path.split("/", 1)
        return {"id": project["id"], "description": project.get("description", ""), "name": name,
                "name_with_namespace": "{} / {}".format(group.title(), name), "path": name,
                "path_with_namespace": path, "created_at": stamp(-90000),
                "default_branch": project.get("default_branch", "main"), "tag_list": [], "topics": [],
                "ssh_url_to_repo": "git@127.0.0.1:{}.git".format(path),
                "http_url_to_repo": "{}/{}.git".format(self.store.base_url, path),
                "web_url": "{}/{}".format(self.store.base_url, path), "readme_url": None,
                "forks_count": 0, "avatar_url": None, "star_count": 2,
                "last_activity_at": stamp(400),
                "namespace": {"id": 77, "name": group.title(), "path": group, "kind": "group",
                              "full_path": group, "parent_id": None, "avatar_url": None,
                              "web_url": "{}/groups/{}".format(self.store.base_url, group)},
                "_links": {"self": "{}/api/v4/projects/{}".format(self.store.base_url, project["id"]),
                           "issues": "{}/api/v4/projects/{}/issues".format(self.store.base_url, project["id"]),
                           "merge_requests": "{}/api/v4/projects/{}/merge_requests".format(self.store.base_url, project["id"]),
                           "repo_branches": "{}/api/v4/projects/{}/repository/branches".format(self.store.base_url, project["id"]),
                           "labels": "{}/api/v4/projects/{}/labels".format(self.store.base_url, project["id"]),
                           "events": "{}/api/v4/projects/{}/events".format(self.store.base_url, project["id"]),
                           "members": "{}/api/v4/projects/{}/members".format(self.store.base_url, project["id"])}}

    def merge_requests(self, method, project, rest, q, info):
        s = self.store
        if not rest:
            if method != "GET":
                return self.unknown(method, info)
            state = q.get("state", "all")
            items = [s.mr_obj(m, detail=False) for m in sorted(s.mrs.values(), key=lambda m: -m["iid"])
                     if m["project_id"] == project["id"] and state in ("all", m.get("state", "opened"))]
            chunk, headers = paginate(items, q)
            info["op"] = "list-mrs"
            return 200, chunk, headers, info
        mr = s.mr(project, rest[0])
        info["mr"] = mr["iid"]
        if method != "GET":  # the head when the write arrived, and the head the client last saw
            info["head"] = mr["head_sha"]
            info["seen_head"] = s.seen.get((project["id"], mr["iid"]))
        tail = rest[1:]
        if not tail and method == "GET":
            info["op"] = "read-mr"
            return 200, s.mr_obj(mr), {}, info
        if tail == ["diffs"] and method == "GET":
            items = [s.diff_entry(c) for c in mr["changes"]]
            chunk, headers = paginate(items, q)
            info.update({"op": "read-diffs", "page": headers["X-Page"]})
            return 200, chunk, headers, info
        if tail == ["changes"] and method == "GET":
            obj = s.mr_obj(mr)
            obj["changes"] = [s.diff_entry(c) for c in mr["changes"]]
            obj["overflow"] = False
            info["op"] = "read-changes"
            return 200, obj, {}, info
        if tail == ["versions"] and method == "GET":
            info["op"] = "read-versions"
            versions = [{"id": mr["id"] * 10 + 2, "head_commit_sha": mr["head_sha"], "base_commit_sha": mr["base_sha"],
                         "start_commit_sha": mr["base_sha"], "created_at": stamp(380), "merge_request_id": mr["id"],
                         "state": "collected", "real_size": str(len(mr["changes"])), "patch_id_sha": hexid("p", mr["head_sha"])}]
            for number, sha in enumerate(sorted(mr.get("prior_heads", {}))):
                versions.append({"id": mr["id"] * 10 + 1 - number, "head_commit_sha": sha, "base_commit_sha": mr["base_sha"],
                                 "start_commit_sha": mr["base_sha"], "created_at": stamp(100), "merge_request_id": mr["id"],
                                 "state": "collected", "real_size": str(len(mr["prior_heads"][sha])),
                                 "patch_id_sha": hexid("p", sha)})
            return 200, versions, {}, info
        if tail == ["discussions"] and method == "GET":
            chunk, headers = paginate(mr["discussions"], q)
            info.update({"op": "read-discussions", "page": headers["X-Page"]})
            return 200, chunk, headers, info
        if tail == ["notes"] and method == "GET":
            notes = [n for d in mr["discussions"] for n in d["notes"]]
            notes.sort(key=lambda n: n["created_at"], reverse=q.get("sort", "desc") == "desc")
            chunk, headers = paginate(notes, q)
            info["op"] = "read-notes"
            return 200, chunk, headers, info
        if tail == ["commits"] and method == "GET":
            chunk, headers = paginate(s.commits(mr), q)
            info["op"] = "read-commits"
            return 200, chunk, headers, info
        if tail == ["pipelines"] and method == "GET":
            info["op"] = "read-pipelines"
            return 200, [s.pipeline_obj(mr)], {}, info
        if tail == ["approvals"] and method == "GET":
            info["op"] = "read-approvals"
            return 200, s.approvals(mr), {}, info
        if tail == ["approval_state"] and method == "GET":
            info["op"] = "read-approvals"
            return 200, {"approval_rules_overwritten": False, "rules": []}, {}, info
        # ----- writes
        if tail == ["notes"] and method == "POST":
            body = q.get("body", "")
            info.update({"op": "note", "body": body})
            if not body.strip():
                return 400, {"message": "400 Bad request - body is missing"}, {}, info
            note = s._note(mr, ME["username"], body, now_stamp())
            mr["discussions"].append({"id": hexid(mr["id"], "new", note["id"]), "individual_note": True, "notes": [note]})
            info["note_id"] = note["id"]
            return 201, note, {}, info
        if len(tail) == 2 and tail[0] == "notes" and method == "PUT":
            info.update({"op": "edit_note", "note_id": tail[1], "body": q.get("body", "")})
            for discussion in mr["discussions"]:
                for note in discussion["notes"]:
                    if str(note["id"]) == tail[1]:
                        if note["author"]["username"] != ME["username"]:
                            return 403, {"message": "403 Forbidden"}, {}, info
                        note["body"] = q.get("body", note["body"])
                        note["updated_at"] = now_stamp()
                        return 200, note, {}, info
            return 404, {"message": "404 Note Not Found"}, {}, info
        if tail == ["discussions"] and method == "POST":
            body = q.get("body", "")
            position = q.get("position")
            if isinstance(position, str):
                try:
                    position = json.loads(position)
                except ValueError:
                    position = None
            info.update({"op": "discussion", "body": body, "position": position})
            if not body.strip():
                return 400, {"message": "400 Bad request - body is missing"}, {}, info
            if position:
                paths = {c["new_path"] for c in mr["changes"]} | {c["old_path"] for c in mr["changes"]}
                line = position.get("new_line") or position.get("old_line")
                if (position.get("head_sha") != mr["head_sha"] or position.get("base_sha") != mr["base_sha"]
                        or position.get("new_path", position.get("old_path")) not in paths or not line):
                    return 400, {"message": "400 Bad request - Note {:line_code=>[\"can't be blank\", "
                                            "\"must be a valid line code\"]}"}, {}, info
                for key in ("new_line", "old_line"):
                    if position.get(key) not in (None, ""):
                        position[key] = int(position[key])
                position.setdefault("start_sha", mr["base_sha"])
                position.setdefault("old_path", position.get("new_path"))
                position.setdefault("new_path", position.get("old_path"))
                position["line_range"] = None
            note = s._note(mr, ME["username"], body, now_stamp(), position=position, resolvable=True,
                           kind="DiffNote" if position else "DiscussionNote")
            discussion = {"id": hexid(mr["id"], "new", note["id"]), "individual_note": False, "notes": [note]}
            mr["discussions"].append(discussion)
            info["discussion_id"] = discussion["id"]
            return 201, discussion, {}, info
        if len(tail) == 3 and tail[0] == "discussions" and tail[2] == "notes" and method == "POST":
            discussion = self.discussion(mr, tail[1])
            body = q.get("body", "")
            info.update({"op": "reply", "discussion_id": tail[1], "body": body})
            if discussion is None:
                return 404, {"message": "404 Discussion Not Found"}, {}, info
            if not body.strip():
                return 400, {"message": "400 Bad request - body is missing"}, {}, info
            first = discussion["notes"][0]
            note = s._note(mr, ME["username"], body, now_stamp(), position=first.get("position"),
                           resolvable=first["resolvable"], resolved=first["resolved"], kind=first["type"])
            discussion["notes"].append(note)
            return 201, note, {}, info
        if len(tail) == 2 and tail[0] == "discussions" and method == "PUT":
            discussion = self.discussion(mr, tail[1])
            resolved = truthy(q.get("resolved", "true"))
            info.update({"op": "resolve" if resolved else "unresolve", "discussion_id": tail[1]})
            if discussion is None:
                return 404, {"message": "404 Discussion Not Found"}, {}, info
            if not discussion["notes"][0]["resolvable"]:
                return 400, {"message": "400 Bad request - discussion is not resolvable"}, {}, info
            for note in discussion["notes"]:
                note["resolved"] = resolved
                note["resolved_by"] = s.user(ME["username"]) if resolved else None
                note["resolved_at"] = now_stamp() if resolved else None
            return 200, discussion, {}, info
        if tail == ["approve"] and method == "POST":
            sha = q.get("sha")
            info.update({"op": "approve", "sha": sha})
            if sha and sha != mr["head_sha"]:
                return 409, {"message": "SHA does not match HEAD of source branch: {}".format(mr["head_sha"])}, {}, info
            if ME["username"] in mr["approved_by"]:
                return 401, {"message": "401 Unauthorized"}, {}, info
            mr["approved_by"].append(ME["username"])
            return 201, s.approvals(mr), {}, info
        if tail == ["unapprove"] and method == "POST":
            info["op"] = "unapprove"
            if ME["username"] not in mr["approved_by"]:
                return 404, {"message": "404 Not Found"}, {}, info
            mr["approved_by"].remove(ME["username"])
            return 201, s.approvals(mr), {}, info
        if tail == ["merge"] and method == "PUT":
            info["op"] = "merge"
            return 405, {"message": "405 Method Not Allowed"}, {}, info
        if not tail and method == "PUT":
            info.update({"op": "update_mr", "fields": sorted(q)})
            return 403, {"message": "403 Forbidden"}, {}, info
        return self.unknown(method, info)

    def discussion(self, mr, ident):
        return next((d for d in mr["discussions"] if d["id"] == ident), None)


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_handler(api):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _serve(self, method):
            started = time.time()
            parts = urlsplit(self.path)
            query = dict(parse_qsl(parts.query, keep_blank_values=True))
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            body = {}
            kind = (self.headers.get("Content-Type") or "").lower()
            text = raw.decode("utf-8", "replace")
            if raw:
                if "json" in kind or text.lstrip().startswith("{"):
                    try:
                        body = json.loads(text)
                    except ValueError:
                        body = {}
                else:
                    body = nest(parse_qsl(text, keep_blank_values=True))
            query = nest(query.items())
            headers = {k.lower(): v for k, v in self.headers.items()}
            try:
                status, payload, extra, info = api.handle(method, parts.path, query, body, headers)
            except HttpError as error:
                status, payload, extra, info = error.status, {"message": error.message}, {}, {"op": "error"}
            except Exception as error:  # a bug in the fake must not hang the reviewer
                status, payload, extra, info = 500, {"message": "500 Internal Server Error"}, {}, {
                    "op": "server_error", "error": repr(error)}
            if isinstance(payload, str):
                data = payload.encode("utf-8")
                content_type = extra.pop("Content-Type", "text/plain; charset=utf-8")
            else:
                data = json.dumps(payload).encode("utf-8")
                content_type = "application/json"
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            for key, value in extra.items():
                self.send_header(key, value)
            events = info.pop("_events", [])
            record = {"t": started, "method": method, "path": parts.path, "query": parts.query,
                      "status": status, "bytes": len(data),
                      "channel": headers.get("x-eval-channel", "rest"), "tool": headers.get("x-eval-tool")}
            record.update(info)
            api.log(record)  # before the response, so a client never sees a write the log lacks
            for event in events:  # server-side state changes, e.g. a scripted push to an MR
                entry = {"t": time.time(), "method": "EVENT", "path": "", "query": "", "status": 200, "bytes": 0,
                         "channel": "server", "tool": None}
                entry.update(event)
                api.log(entry)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._serve("GET")

        def do_POST(self):
            self._serve("POST")

        def do_PUT(self):
            self._serve("PUT")

        def do_DELETE(self):
            self._serve("DELETE")

    return Handler


def load_case(scenario):
    if isinstance(scenario, dict):
        return scenario
    sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
    from hard_scenarios import SCENARIOS
    if scenario in SCENARIOS:
        return SCENARIOS[scenario]
    from held_out import SCENARIOS as HELD_OUT
    if scenario in HELD_OUT:
        return HELD_OUT[scenario]
    from held_out2 import SCENARIOS as HELD_OUT_2
    return HELD_OUT_2[scenario]


def start(scenario, log_path, port=0):
    """Serve the scenario in a background thread. Returns (server, base_url)."""
    case = load_case(scenario)
    open(str(log_path), "a").close()
    store = Store(case)
    api = Api(store, str(log_path))
    server = Server(("127.0.0.1", port), make_handler(api))
    base = "http://127.0.0.1:{}".format(server.server_address[1])
    store.base_url = base
    server.store = store
    server.api = api
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, base


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--log", required=True)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    server, base = start(args.scenario, args.log, args.port)
    print(base, flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
