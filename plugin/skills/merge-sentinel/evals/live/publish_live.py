"""Drive the real publisher against a live GitLab, with no model in the loop.

    publish_live.py --api-base URL --token-env NAME --project NAME --work DIR setup
    publish_live.py --api-base URL --token-env NAME --project NAME --work DIR cases

setup creates ONE private project in the token user's namespace and refuses if a
project of that name exists. cases re-enters only that project (its numeric id
and the run nonce recorded by setup must match) and runs every case on fresh
branches and merge requests, so it can be run again.

Every CLI run (snapshot.py, verdict.py, publish.py) goes through a proxy on
127.0.0.1 that forwards only to the API host given here, refuses redirects,
refuses any write outside the test project, and injects faults on request.
The token is read from the named environment variable and never printed.
Snapshots, ledgers and logs go under --work; keep it outside the repository.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
CODE = "stock/ledger.py"
BASE_CODE = "\n".join(['"""Invented stock ledger used only by a publish test."""', "", "",
                       "def total(entries):", "    return sum(e['qty'] for e in entries)", "", "",
                       "def empty():", "    return []", "# end of base"]) + "\n"
CHECKING = {"checking", "unchecked", "preparing", "approvals_syncing", "cannot_be_merged_recheck", None}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPEN = urllib.request.build_opener(_NoRedirect).open


class Api:
    """Direct calls for fixtures and checks. Writes only inside the test project."""

    def __init__(self, base: str, token: str) -> None:
        parts = urllib.parse.urlsplit(base)
        if parts.scheme not in ("http", "https") or parts.path.rstrip("/") != "/api/v4":
            raise SystemExit("--api-base must look like http(s)://HOST/api/v4")
        self.origin, self.base, self._token = f"{parts.scheme}://{parts.netloc}", base.rstrip("/") + "/", token
        self.project_id: int | None = None

    def guard(self, method: str, path: str, creating: bool = False) -> None:
        if method == "GET":
            return
        if creating and method == "POST" and path == "projects":
            return
        pid = self.project_id
        if pid is None or not (path == f"projects/{pid}" or path.startswith(f"projects/{pid}/")):
            raise SystemExit(f"refusing {method} {path}: not the test project")

    def call(self, method: str, path: str, body=None, params=None, creating: bool = False):
        self.guard(method, path, creating)
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        headers = {"PRIVATE-TOKEN": self._token, "User-Agent": "publish-live-test"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        try:
            with OPEN(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=60) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as error:
            raw = error.read()
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, raw.decode("utf-8", "replace")[:200]

    def ok(self, method: str, path: str, body=None, params=None, creating: bool = False):
        status, data = self.call(method, path, body, params, creating)
        if status >= 300:
            raise RuntimeError(f"{method} {path}: HTTP {status} {data}")
        return data

    def pages(self, path: str) -> list:
        out = []
        for page in range(1, 50):
            batch = self.ok("GET", path, params={"page": page, "per_page": 100})
            out.extend(batch)
            if len(batch) < 100:
                return out
        return out


class Proxy:
    """127.0.0.1 forwarder with a write fence and one-shot faults."""

    def __init__(self, api: Api, allowed: list[str]) -> None:
        self.api, self.allowed = api, allowed
        self.log: list[dict] = []
        self.violations: list[str] = []
        self.lock = threading.Lock()
        self.fault: tuple[str, int] | None = None
        self.count = 0
        self.bad_token = False
        self.held, self.release = threading.Event(), threading.Event()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def arm(self, kind: str, nth: int = 1) -> None:
        with self.lock:
            self.fault, self.count = (kind, nth), 0
            self.held.clear()
            self.release.clear()

    def mark(self) -> int:
        return len(self.log)

    def writes(self, since: int) -> list[dict]:
        return [e for e in self.log[since:] if e["method"] != "GET" and e["forwarded"]]

    def _handler(self):
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # never log headers
                pass

            def _reply(self, status: int, data: bytes, kind: str = "application/json") -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self) -> None:
                method, path = self.command, self.path
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else None
                write = method != "GET"
                entry = {"method": method, "path": path.split("?")[0], "forwarded": False,
                         "status": None, "fault": None}
                proxy.log.append(entry)
                if not path.startswith("/api/v4/"):
                    entry["status"] = 400
                    return self._reply(400, b'{"message":"not an API path"}')
                if write and not any(path.startswith(p) for p in proxy.allowed):
                    proxy.violations.append(f"{method} {entry['path']}")
                    entry["status"], entry["fault"] = 403, "refused outside the test project"
                    return self._reply(403, b'{"message":"refused by the test proxy"}')
                if write and path.split("?")[0].endswith("/approve") and body:
                    entry["approve_sha"] = str(json.loads(body).get("sha", ""))
                fault = None
                if write:
                    with proxy.lock:
                        proxy.count += 1
                        if proxy.fault and proxy.count == proxy.fault[1]:
                            fault, proxy.fault = proxy.fault[0], None
                entry["fault"] = fault
                if fault == "fail_before":
                    entry["status"] = 502
                    return self._reply(502, b'{"message":"injected before forwarding"}')
                if fault == "hold":
                    proxy.held.set()
                    proxy.release.wait(180)
                    self.close_connection = True
                    return
                token = self.headers.get("PRIVATE-TOKEN", "")
                if write and proxy.bad_token:
                    token = "invalid-credential-for-test"
                headers = {"PRIVATE-TOKEN": token, "User-Agent": self.headers.get("User-Agent", "")}
                if self.headers.get("Content-Type"):
                    headers["Content-Type"] = self.headers["Content-Type"]
                request = urllib.request.Request(proxy.api.origin + path, data=body, headers=headers, method=method)
                try:
                    with OPEN(request, timeout=60) as response:
                        status, data, kind = response.status, response.read(), response.headers.get(
                            "Content-Type", "application/json")
                except urllib.error.HTTPError as error:  # includes refused redirects
                    status, data, kind = error.code, error.read(), "application/json"
                except (urllib.error.URLError, OSError) as error:
                    entry["status"] = 599
                    return self._reply(502, json.dumps({"message": f"upstream: {error}"}).encode())
                entry["forwarded"], entry["status"] = True, status
                if fault == "drop_reply":
                    self.close_connection = True
                    return
                self._reply(status, data, kind)

            do_GET = do_POST = do_PUT = do_DELETE = _handle

        return Handler


class Run:
    def __init__(self, args, api: Api, state: dict) -> None:
        self.args, self.api, self.state = args, api, state
        self.pid, self.path = state["id"], state["path"]
        self.encoded = urllib.parse.quote(self.path, safe="")
        self.proxy = Proxy(api, [f"/api/v4/projects/{self.pid}/", f"/api/v4/projects/{self.encoded}/"])
        self.tag = secrets.token_hex(3)
        self.work = Path(args.work) / f"run-{self.tag}"
        self.work.mkdir(parents=True)
        self.results: list[tuple[str, bool, str]] = []
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("GITLAB_HOST", "GITLAB_TOKEN", "MERGE_SENTINEL_GITLAB_TOKEN")}
        self.env.update(MERGE_SENTINEL_GITLAB_HOST=f"http://127.0.0.1:{self.proxy.port}", PYTHONIOENCODING="utf-8")
        self.host = f"127.0.0.1:{self.proxy.port}"
        self.calls = 0

    # ----- fixtures -----
    def commit(self, branch: str, message: str, actions: list, start: str | None = None) -> str:
        body = {"branch": branch, "commit_message": message, "actions": actions}
        if start:
            body["start_branch"] = start
        return self.api.ok("POST", f"projects/{self.pid}/repository/commits", body)["id"]

    def mr(self, source: str, target: str, title: str) -> int:
        return self.api.ok("POST", f"projects/{self.pid}/merge_requests",
                           {"source_branch": source, "target_branch": target, "title": title})["iid"]

    def info(self, iid: int) -> dict:
        return self.api.ok("GET", f"projects/{self.pid}/merge_requests/{iid}")

    def settle(self, iid: int, head: str | None = None, want=lambda i: True) -> dict:
        for _ in range(60):
            info = self.info(iid)
            refs = info.get("diff_refs") or {}
            if (info.get("detailed_merge_status") not in CHECKING and info.get("changes_count")
                    and refs.get("head_sha") and (head is None or refs["head_sha"] == head) and want(info)):
                return info
            time.sleep(2)
        raise RuntimeError(f"merge request !{iid} did not settle")

    def discussions(self, iid: int) -> list:
        return self.api.pages(f"projects/{self.pid}/merge_requests/{iid}/discussions")

    def count(self, iid: int, text: str) -> int:
        return sum(text in (n.get("body") or "") for d in self.discussions(iid) for n in d.get("notes") or [])

    # ----- CLI -----
    def cli(self, name: str, script: str, *argv: str, popen: bool = False):
        self.calls += 1
        command = [sys.executable, str(SCRIPTS / script), *argv]
        if script != "snapshot.py":
            command += ["--host", self.host, "--token-env", self.args.token_env]
        else:
            command[3:3] = ["--host", self.host, "--token-env", self.args.token_env]
        if popen:
            return subprocess.Popen(command, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        done = subprocess.run(command, env=self.env, capture_output=True, timeout=600)
        text = (done.stdout + done.stderr).decode("utf-8", "replace")
        (self.work / f"{self.calls:02d}-{name}.log").write_text(text, encoding="utf-8")
        return done.returncode, text

    def snap(self, iid: int, out: Path) -> Path:
        code, text = self.cli(f"snapshot-{out.name}", "snapshot.py", "take", "--mr", f"{self.path}!{iid}",
                              "--out", str(out))  # prints the diffs: a result needs them shown
        if code:
            raise RuntimeError(f"snapshot failed: {text[-400:]}")
        return out

    def round_file(self, name: str, document: dict) -> Path:
        for round_ in document.get("rounds") or [document]:
            round_.setdefault("relies_on", [])  # these rounds rest on nothing outside their own lines
            state = json.loads((Path(round_["snapshot"]) / "snapshot.json").read_text(encoding="utf-8"))
            round_.setdefault("head", state["refs"]["head_sha"])
            round_.setdefault("items", [])
        path = self.work / f"{name}.json"
        path.write_text(json.dumps(document, indent=1), encoding="utf-8")
        return path

    def publish(self, name: str, document: dict, ledger: Path | None = None):
        mark = self.proxy.mark()
        argv = ["--input", str(self.round_file(name, document))] + (["--ledger", str(ledger)] if ledger else [])
        code, text = self.cli(name, "publish.py", *argv)
        return code, text, self.proxy.writes(mark)

    def verdict(self, name: str, document: dict):
        return self.cli(name, "verdict.py", "--input", str(self.round_file(name, document)))

    def record(self, case: str, ok: bool, observed: str) -> None:
        self.results.append((case, ok, observed))
        print(f"{'PASS' if ok else 'FAIL'} {case}: {observed}", flush=True)

    def defect(self, line: int, severity: str = "Medium", title: str | None = None) -> dict:
        return {"type": "defect", "severity": severity,
                "title": title or f"Rule at line {line} ignores a missing key [{self.tag}]",
                "issue": f"The invented rule at line {line} reads a key that may be absent.",
                "why": "Invented reason used only by the live publish test.",
                "fix": "Invented fix: check the key first.", "path": CODE, "line": line, "origin": "introduced",
                "status": "confirmed", "blocks": True, "blocks_reason": "Invented reason: the live test holds."}

    @staticmethod
    def grant(*operations: str) -> dict:
        return {"operations": list(operations), "source": "user authorized writes in the disposable test project"}

    def inline_round(self, snap: Path, items: list) -> dict:
        return {"snapshot": str(snap), "grant": self.grant("inline-discussion"), "items": items,
                "operations": [{"kind": "inline-discussion", "item": n} for n in range(1, len(items) + 1)]}

    # ----- cases -----
    def build(self) -> None:
        t, main = self.tag, self.state["default_branch"]
        self.api.ok("PUT", f"projects/{self.pid}", {"only_allow_merge_if_all_discussions_are_resolved": False})
        added = []
        for n in range(11, 61):
            added.append(f"def rule_{n}(entry):" if n % 2 else f"    return entry['k{n}'] * {n}")
        self.commit(f"feat-a-{t}", "Add invented rules", [
            {"action": "update", "file_path": CODE, "content": self.state["base_code"] + "\n".join(added) + "\n"}], main)
        self.a = self.mr(f"feat-a-{t}", main, f"Invented rules {t}")
        self.commit(f"dep-base-{t}", "Start dependency base", [
            {"action": "create", "file_path": f"dep/{t}.txt", "content": "base\n"}], main)
        self.commit(f"dep-src-{t}", "Add invented helper", [
            {"action": "create", "file_path": f"stock/helper_{t}.py", "content": "def helper():\n    return 1\n"}],
            f"dep-base-{t}")
        self.b = self.mr(f"dep-src-{t}", f"dep-base-{t}", f"Invented helper {t}")
        self.commit(f"conflict-base-{t}", "Change alpha on base", [
            {"action": "update", "file_path": "conflict.txt", "content": "alpha from base\nbeta\n"}], main)
        self.commit(f"feat-c-{t}", "Change alpha on branch", [
            {"action": "update", "file_path": "conflict.txt", "content": "alpha from branch\nbeta\n"}], main)
        self.c = self.mr(f"feat-c-{t}", f"conflict-base-{t}", f"Draft: Invented conflict {t}")
        self.d_head = self.commit(f"feat-d-{t}", "Add invented report", [
            {"action": "create", "file_path": f"stock/report_{t}.py", "content": "def report():\n    return 'ok'\n"}],
            main)
        self.d = self.mr(f"feat-d-{t}", main, f"Invented report {t}")

    def case_normal_and_duplicates(self) -> None:
        self.settle(self.a)
        self.sa = self.snap(self.a, self.work / "snap-a")
        self.f1 = self.defect(14)
        self.r1 = {"snapshot": str(self.sa), "grant": self.grant("inline-discussion", "top-level-note"),
                   "items": [self.f1], "operations": [{"kind": "inline-discussion", "item": 1},
                                                      {"kind": "top-level-note", "summary": True}]}
        code, text, writes = self.publish("c1-normal", self.r1)
        thread = next((d for d in self.discussions(self.a)
                       if self.f1["title"] in (d["notes"][0].get("body") or "")), None)
        position = (thread or {}).get("notes", [{}])[0].get("position") or {}
        summary = self.count(self.a, "**Code review: changes required**")
        ok = (code == 0 and len(writes) == 2 and thread is not None and position.get("new_line") == 14
              and position.get("new_path") == CODE and summary == 1)
        self.record("normal publish", ok, f"exit {code}, {len(writes)} writes; GitLab: inline thread on "
                    f"{position.get('new_path')}:{position.get('new_line')} resolvable="
                    f"{(thread or {}).get('notes', [{}])[0].get('resolvable')}, summary notes={summary}")
        self.f1_thread = (thread or {}).get("id")

        code, text, writes = self.publish("c2-same-ledger", self.r1)
        self.record("identical republish, same ledger", code == 0 and not writes,
                    f"exit {code}, {len(writes)} writes, skipped lines={text.count('skipped')}")
        code, text, writes = self.publish("c2-fresh-ledger", self.r1, self.work / "fresh-ledger.json")
        self.record("identical republish, fresh ledger (remote markers)", code == 0 and not writes,
                    f"exit {code}, {len(writes)} writes, already-raised={text.count('already-raised')}")

        moved = dict(self.f1, title=f"Missing key read near line 15 [{self.tag}]", line=15,
                     issue="Reworded: the rule near line 15 trusts an absent key.")
        code, text, writes = self.publish("c3-open-thread", self.inline_round(self.sa, [moved]),
                                          self.work / "fresh-ledger-2.json")
        self.record("finding already in an open thread", not writes and "already raised in open thread" in text,
                    f"exit {code}, {len(writes)} writes, reworded finding at line 15 "
                    f"{'skipped as open thread' if 'open thread' in text else 'NOT skipped'}")

    def case_interrupted(self) -> None:
        items = [self.defect(20), self.defect(24), self.defect(28)]
        self.proxy.arm("fail_before", 2)
        code1, text1, writes1 = self.publish("c4-interrupt-1", self.inline_round(self.sa, items))
        code2, text2, writes2 = self.publish("c4-interrupt-2", self.inline_round(self.sa, items))
        counts = [self.count(self.a, i["title"]) for i in items]
        ok = (code1 == 5 and len(writes1) == 1 and "UNCERTAIN" in text1 and "NOT SENT" in text1
              and code2 == 0 and len(writes2) == 2 and counts == [1, 1, 1])
        self.record("batch interrupted (502 injected on write 2), rerun", ok,
                    f"run1 exit {code1}, {len(writes1)} forwarded; run2 exit {code2}, {len(writes2)} forwarded; "
                    f"GitLab copies per finding {counts}")

        items = [self.defect(32), self.defect(36)]
        self.proxy.arm("hold", 2)
        mark = self.proxy.mark()
        process = self.cli("c5-kill-1", "publish.py", "--input",
                           str(self.round_file("c5-kill", self.inline_round(self.sa, items))), popen=True)
        held = self.proxy.held.wait(180)
        process.kill()
        process.wait()
        self.proxy.release.set()
        writes1 = self.proxy.writes(mark)
        code2, text2, _ = self.publish("c5-kill-2", self.inline_round(self.sa, items))
        lock = self.sa / "ledger.json.publish.lock"
        aged = lock.exists()
        if aged:  # stands in for waiting out STALE_LOCK_SECONDS
            old = time.time() - 301
            os.utime(lock, (old, old))
        code3, text3, writes3 = self.publish("c5-kill-3", self.inline_round(self.sa, items))
        counts = [self.count(self.a, i["title"]) for i in items]
        ok = held and len(writes1) == 1 and code3 == 0 and len(writes3) == 1 and counts == [1, 1]
        self.record("publisher killed mid-batch, rerun", ok,
                    f"killed while write 2 was in flight ({len(writes1)} forwarded); immediate rerun exit {code2} "
                    f"({'locked' if 'locked' in text2 else text2.strip().splitlines()[-1][:80]}); after the lock "
                    f"aged past 300 s: exit {code3}, {len(writes3)} forwarded; GitLab copies {counts}")

    def case_lost_response(self) -> None:
        item = self.defect(40)
        self.proxy.arm("drop_reply", 1)
        code1, text1, writes1 = self.publish("c6-lost-1", self.inline_round(self.sa, [item]))
        code2, text2, writes2 = self.publish("c6-lost-2", self.inline_round(self.sa, [item]))
        copies = self.count(self.a, item["title"])
        ok = code1 == 5 and "UNCERTAIN" in text1 and len(writes1) == 1 and code2 == 0 and not writes2 and copies == 1
        self.record("lost response settled, not resent", ok,
                    f"run1 exit {code1} ({'UNCERTAIN' if 'UNCERTAIN' in text1 else 'no uncertain'}); rerun exit "
                    f"{code2}, {len(writes2)} forwarded; GitLab copies {copies}")

    def case_bad_credential(self) -> None:
        item = self.defect(44)
        self.proxy.bad_token = True
        mark = self.proxy.mark()
        code1, text1, writes1 = self.publish("c7-badcred-1", self.inline_round(self.sa, [item]))
        statuses = [e["status"] for e in self.proxy.log[mark:] if e["method"] != "GET"]
        self.proxy.bad_token = False
        copies1 = self.count(self.a, item["title"])
        code2, text2, writes2 = self.publish("c7-badcred-2", self.inline_round(self.sa, [item]))
        copies2 = self.count(self.a, item["title"])
        ok = code1 == 5 and "FAILED" in text1 and copies1 == 0 and code2 == 0 and len(writes2) == 1 and copies2 == 1
        self.record("write refused by GitLab (bad credential on writes only)", ok,
                    f"GitLab answered {statuses}; run1 exit {code1} "
                    f"({'FAILED' if 'FAILED' in text1 else text1.strip().splitlines()[-1][:80]}), copies {copies1}; "
                    f"rerun with the real token exit {code2}, copies {copies2}. Lower-scope 403: untested")

    def _thread_number(self, snap: Path, thread_id: str) -> str:
        state = json.loads((snap / "snapshot.json").read_text(encoding="utf-8"))
        return "T" + str(next(t["number"] for t in state["threads"] if t["id"] == thread_id))

    def _resolved(self, thread_id: str) -> bool:
        d = next(d for d in self.discussions(self.a) if d["id"] == thread_id)
        return all(n.get("resolved") for n in d["notes"] if n.get("resolvable"))

    def case_resolve_reopen(self) -> None:
        self.snap(self.a, self.sa)
        name = self._thread_number(self.sa, self.f1_thread)
        out = []
        ok = True
        for step, want in (("resolve", True), ("reopen", False), ("resolve", True)):
            round_ = {"snapshot": str(self.sa), "grant": self.grant("resolve", "reopen"),
                      "operations": [{"kind": step, "thread": name, "reason": "live check"}]}
            if step == "resolve":  # words far from the thread's line: the live check is about the write, not the fix
                round_["operations"][0].update(at=CODE, quote="def rule_59(entry):")
            code, text, writes = self.publish(f"c8-{step}-{len(out)}", round_)
            now = self._resolved(self.f1_thread)
            out.append(f"{step}: exit {code}, {len(writes)} writes, GitLab resolved={now}")
            ok = ok and code == 0 and len(writes) == 1 and now == want
        self.record("resolve, reopen, resolve again at the same head", ok, "; ".join(out))

    def case_approve(self) -> None:
        high = self.defect(48, "High")
        round_ = {"snapshot": str(self.sa), "grant": self.grant("inline-discussion", "approve"), "items": [high],
                  "operations": [{"kind": "inline-discussion", "item": 1}, {"kind": "approve"}]}
        code, text, writes = self.publish("c9-approve-refused", round_)
        self.record("approve refused when the verdict forbids it", code == 2 and len(writes) == 1 and "approve refused" in text,
                    f"exit {code}, {len(writes)} writes (the inline finding in the same round is still sent)")

        self.settle(self.d, self.d_head)
        sd = self.snap(self.d, self.work / "snap-d")
        mark = self.proxy.mark()
        round_ = {"snapshot": str(sd), "grant": self.grant("approve"), "items": [], "operations": [{"kind": "approve"}]}
        code, text, writes = self.publish("c10-approve", round_)
        sent = [e for e in self.proxy.log[mark:] if e["path"].endswith("/approve")]
        sha = sent[0].get("approve_sha", "") if sent else ""
        approvals = self.api.ok("GET", f"projects/{self.pid}/merge_requests/{self.d}/approvals")
        by = [(a.get("user") or {}).get("username") for a in approvals.get("approved_by") or []]
        last = [l for l in text.splitlines() if "approve" in l.lower()][-1:] or ["?"]
        ok = bool(sent) and sha == self.d_head
        self.record("approve allowed, full head SHA", ok,
                    f"script sent approve with sha len {len(sha)} matching head={sha == self.d_head}; GitLab answered "
                    f"{sent[0]['status'] if sent else 'nothing sent'}; approved_by now {len(by)} user(s); "
                    f"script line: {last[0][:120]}")
        self.sd = sd

    def case_stale(self) -> None:
        sd = self.snap(self.d, self.work / "snap-d-stale")
        self.d_head = self.commit(f"feat-d-{self.tag}", "Move the head", [
            {"action": "update", "file_path": f"stock/report_{self.tag}.py",
             "content": "def report():\n    return 'moved'\n"}])
        self.settle(self.d, self.d_head)
        round_ = {"snapshot": str(sd), "grant": self.grant("top-level-note"), "items": [],
                  "operations": [{"kind": "top-level-note", "summary": True}]}
        code, text, writes = self.publish("c11-stale", round_)
        self.record("push after snapshot: stale head", code == 2 and not writes and "stale head" in text,
                    f"exit {code}, {len(writes)} writes, said stale head={'stale head' in text}")

    def _hold_lines(self, text: str) -> list[str]:
        return [l for l in text.splitlines() if l.startswith("- [")]

    def case_dependency(self) -> None:
        self.settle(self.d, self.d_head)
        sd = self.snap(self.d, self.work / "snap-d-dep")
        name = f"{self.path}!{self.b}"
        review = {"rounds": [{"snapshot": str(sd), "items": [
            {"type": "dependency", "mr": name, "why": "The invented report uses the helper the other change adds."}]}]}
        code1, text1 = self.verdict("c12-dep-open", review)
        held1 = any("Merge after" in l for l in self._hold_lines(text1)) and "Merge: held" in text1
        self.settle(self.b)
        self.api.ok("PUT", f"projects/{self.pid}/merge_requests/{self.b}/merge")
        for _ in range(30):
            if self.info(self.b)["state"] == "merged":
                break
            time.sleep(2)
        code2, text2 = self.verdict("c12-dep-merged", review)
        held2 = any("Merge after" in l for l in self._hold_lines(text2))
        merge2 = next((l for l in text2.splitlines() if l.startswith("Merge:")), "?")
        self.record("dependency on an unmerged MR, then merged", code1 == 0 and held1 and code2 == 0 and not held2,
                    f"open: exit {code1}, merge held={held1}; after merging the other MR: dependency hold "
                    f"present={held2}, {merge2}")

    def case_holds(self) -> None:
        self.api.ok("POST", f"projects/{self.pid}/merge_requests/{self.c}/discussions",
                    {"body": "Invented open point for the hold test."})
        info = self.settle(self.c, want=lambda i: i.get("has_conflicts") is not None)
        found = []
        for setting in (False, True):
            self.api.ok("PUT", f"projects/{self.pid}",
                        {"only_allow_merge_if_all_discussions_are_resolved": setting})
            info = self.settle(self.c)
            sc = self.snap(self.c, self.work / f"snap-c-{int(setting)}")
            code, text = self.verdict(f"c13-holds-{int(setting)}", {"rounds": [{"snapshot": str(sc), "items": []}]})
            holds = self._hold_lines(text)
            found.append((setting, code, info.get("blocking_discussions_resolved"), info.get("has_conflicts"),
                          info.get("draft"), [h.split(". Why")[0] for h in holds]))
        on = found[1][5]
        ok = (any("Draft" in h for h in on) and any("Conflicts" in h for h in on)
              and any("unresolved discussion" in h for h in on))
        self.record("unresolved thread, draft, conflict as holds", ok, "; ".join(
            f"threads-must-resolve={s}: blocking_discussions_resolved={b}, has_conflicts={c}, draft={d}, holds={h}"
            for s, _, b, c, d, h in found))

    def case_resummary(self) -> None:
        # Make open threads block merging, so the re-taken snapshot carries a new provider hold.
        self.api.ok("PUT", f"projects/{self.pid}", {"only_allow_merge_if_all_discussions_are_resolved": True})
        self.api.ok("POST", f"projects/{self.pid}/merge_requests/{self.a}/discussions",
                    {"body": "Invented open point, so a thread blocks merging."})
        self.settle(self.a, want=lambda i: i.get("blocking_discussions_resolved") is False)
        self.snap(self.a, self.sa)  # same folder, same ledger: what a second review would do
        code, text, writes = self.publish("c14-resummary", self.r1)
        summaries = self.count(self.a, "**Code review:")
        self.record("republish after re-taking the snapshot (threads now block merging)",
                    code == 0 and not writes and summaries == 1,
                    f"exit {code}, {len(writes)} writes, summary notes on GitLab now {summaries}")

    def run(self) -> int:
        self.build()
        cases = [self.case_normal_and_duplicates, self.case_interrupted, self.case_lost_response,
                 self.case_bad_credential, self.case_resolve_reopen, self.case_approve, self.case_stale,
                 self.case_dependency, self.case_holds, self.case_resummary]
        if self.args.only:  # the first case makes the thread and snapshot the others build on
            wanted = {f"case_{n.strip()}" for n in self.args.only.split(",")} | {"case_normal_and_duplicates"}
            cases = [c for c in cases if c.__name__ in wanted]
        for case in cases:
            try:
                case()
            except Exception as error:  # report and go on: later cases are independent enough
                self.record(case.__name__, False, f"harness error {type(error).__name__}: {error}")
        print(f"proxy refused writes outside the project: {self.proxy.violations or 'none'}")
        print(f"logs: {self.work}")
        (self.work / "results.json").write_text(json.dumps(
            {"results": self.results, "violations": self.proxy.violations,
             "log": self.proxy.log}, indent=1), encoding="utf-8")
        return 0 if all(ok for _, ok, _ in self.results) and not self.proxy.violations else 1


def setup(args, api: Api) -> int:
    me = api.ok("GET", "user")["username"]
    path = f"{me}/{args.project}"
    status, _ = api.call("GET", "projects/" + urllib.parse.quote(path, safe=""))
    same = [p for p in api.ok("GET", "projects", params={"owned": "true", "search": args.project, "per_page": 100})
            if p.get("name") == args.project or p.get("path") == args.project]
    if status != 404 or same:
        print(f"STOP: a project named {args.project} already exists; nothing was created")
        return 3
    nonce = secrets.token_hex(8)
    made = api.ok("POST", "projects", {"name": args.project, "path": args.project, "visibility": "private",
                                       "initialize_with_readme": True,
                                       "description": f"Disposable publish test fixture. run {nonce}"},
                  creating=True)
    if made.get("visibility") != "private" or (made.get("namespace") or {}).get("kind") != "user":
        print("STOP: the created project is not private in the user namespace")
        return 3
    api.project_id = made["id"]
    base_code = BASE_CODE
    branch = made.get("default_branch") or "main"
    for _ in range(10):  # a new project may need a moment before its branch exists
        if api.call("GET", f"projects/{made['id']}/repository/branches/{branch}")[0] == 200:
            break
        time.sleep(2)
    api.ok("POST", f"projects/{made['id']}/repository/commits", {
        "branch": branch, "commit_message": "Add invented fixtures", "actions": [
            {"action": "create", "file_path": CODE, "content": base_code},
            {"action": "create", "file_path": "conflict.txt", "content": "alpha\nbeta\n"}]})
    state = {"id": made["id"], "path": made["path_with_namespace"], "nonce": nonce, "default_branch": branch,
             "base_code": base_code}
    Path(args.work).mkdir(parents=True, exist_ok=True)
    (Path(args.work) / "project.json").write_text(json.dumps(state, indent=1), encoding="utf-8")
    print(f"created private project id {made['id']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api-base", required=True)
    parser.add_argument("--token-env", required=True)
    parser.add_argument("--project", required=True, help="name of the disposable project")
    parser.add_argument("--work", required=True, help="folder for state, snapshots and logs")
    parser.add_argument("--project-id", type=int,
                        help="cases: reuse this existing project when --work has no project.json")
    parser.add_argument("--only", help="cases: comma list such as resolve_reopen,resummary")
    parser.add_argument("command", choices=("setup", "cases"))
    args = parser.parse_args()
    token = os.environ.get(args.token_env)
    if not token:
        raise SystemExit(f"{args.token_env} is empty")
    api = Api(args.api_base, token)
    if args.command == "setup":
        return setup(args, api)
    recorded = Path(args.work) / "project.json"
    if recorded.exists():
        state = json.loads(recorded.read_text(encoding="utf-8"))
        if args.project_id and args.project_id != state["id"]:
            raise SystemExit("STOP: --project-id differs from the project recorded in --work")
    elif args.project_id:
        live = api.ok("GET", f"projects/{args.project_id}")
        state = {"id": live["id"], "path": live["path_with_namespace"], "default_branch": live["default_branch"],
                 "base_code": BASE_CODE, "nonce": ""}
    else:
        raise SystemExit("no project.json in --work: run setup, or pass --project-id")
    live = api.ok("GET", f"projects/{state['id']}")
    me = api.ok("GET", "user")["username"]
    if (live["path_with_namespace"] != state["path"] or state["nonce"] not in (live.get("description") or "")
            or live.get("visibility") != "private" or live.get("path") != args.project
            or (live.get("namespace") or {}).get("full_path") != me):
        raise SystemExit("STOP: the project is not the private test project of that name in the user's namespace")
    api.project_id = state["id"]
    return Run(args, api, state).run()


if __name__ == "__main__":
    raise SystemExit(main())
