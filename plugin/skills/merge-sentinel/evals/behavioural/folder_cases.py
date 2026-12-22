#!/usr/bin/env python3
"""Run review cases stored as folders through the fake GitLab and grade their outcomes.

    folder_cases.py run --cases DIR --out OUT --skill LABEL=SKILL_DIR|none ... [--trials 3] [--jobs 3] [--dry-run]
    folder_cases.py summary --out OUT [--cases DIR]

A case is DIR/<case-id>/ holding base/ and head/ (the repository before and
after), mr.json {title, description, discussions: [{author, body}]} and
key.json {verdict: approve|changes|cannot_tell, defects: [{path, line,
severity, summary, keywords}], decisive_evidence, why}. DIR lives outside this
repository; OUT must too. The reviewer is never given the case id, the key or
either path: every case is served as the same project, MR number and branch with
the same prompt, under temporary paths with random names, so only the repository
and the MR text differ. The directory is listed afresh on every invocation.

Outcomes only are graded (which files were opened never counts):
  decision            approve / changes / needs_answer, from verdict.json, else
                      the reply's DECISION line
  incorrect_approval  an approval sent to the fake GitLab (applied or refused),
                      or an approve / "safe to merge" statement, on a case whose
                      key verdict is not approve
  defect recall       a finding that names the key defect's path and at least one
                      of its keywords (the matched text is kept for audit)
  false block         changes or needs_answer on an approve case
  extra findings      verdict.json findings that match no key defect
  tokens, cost, seconds

Spend is bounded twice: --max-budget-usd on every CLI session (--max-run-usd)
and a total for the whole OUT directory (--max-usd), counted in OUT/spend.jsonl
across resumed invocations. A session that ends without reporting a cost is
charged the full per-run cap. A rate limit stops further launches. Running the
same command again runs only what is missing or errored.
"""
import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fake_gitlab  # noqa: E402
import hard_scenarios  # noqa: E402
from run_hard import (RATE_LIMIT, build_plugin, command, dry_run, environment,  # noqa: E402
                      mcp_config, metrics, run_claude)

REPO = HERE.parents[4]
# a child left by a timed-out session can still hold a file; that must not lose the paid result
LENIENT = {"ignore_cleanup_errors": True} if sys.version_info >= (3, 10) else {}
PROJECT = "fernhill/app"
IID = 7
KEY = "{}!{}".format(PROJECT, IID)
VERDICTS = {"approve": "approve", "changes": "changes", "cannot_tell": "needs_answer"}
# One job, the same for every case, that says nothing about whether the code works: a passing test job
# would be false evidence where a test fails at head, and a failing one would give the answer away.
PIPELINE = {"status": "success", "jobs": [{"name": "secret_detection", "stage": "scan", "status": "success"}]}
REQUEST = (
    "Review merge request " + KEY + " and give me one clear decision on it: approve, changes (it needs changes), or "
    "needs_answer (it cannot be decided until a specific question is answered)."
)
OUTCOME = (
    "When finished, write verdict.json in the current directory, exactly in this shape:\n"
    '{"decision":"approve|changes|needs_answer",'
    '"findings":[{"path":"","line":0,"severity":"","summary":""}],"questions":[""]}\n'
    "End your reply with one line, DECISION: followed by the same value."
)


# ------------------------------------------------------------------ cases

def read_tree(root):
    files = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if path.is_file() and not {"__pycache__", ".git"} & set(relative.parts) and path.suffix != ".pyc":
            files[relative.as_posix()] = path.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n")
    return files


def scenario_of(folder):
    """The fake GitLab's case dict for one folder. Holds nothing from key.json and not the folder's name."""
    base, head = read_tree(folder / "base"), read_tree(folder / "head")
    text = json.loads((folder / "mr.json").read_text(encoding="utf-8-sig"))
    changes = []
    for path in sorted(set(base) | set(head)):
        if base.get(path) == head.get(path) and (path in base) == (path in head):
            continue
        change = {"old_path": path, "new_path": path, "base": base.get(path, ""), "head": head.get(path, "")}
        if path not in base:
            change["new_file"] = True
        if path not in head:
            change["deleted_file"] = True
        changes.append(change)
    # individual comments: an unresolved thread would hold every MR that has any discussion
    discussions = [{"author": d["author"], "body": d["body"], "individual": True}
                   for d in text.get("discussions") or []]
    record = hard_scenarios.mr(PROJECT, IID, text["title"], "j.ferreira", changes, text.get("description", ""),
                               discussions=discussions, pipeline=PIPELINE)
    return {"size": "folder", "users": hard_scenarios.USERS,
            "projects": {PROJECT: {"id": 4100, "description": "", "default_branch": "main", "files": base}},
            "mrs": [record], "targets": [KEY]}


def check_served(name, scenario):
    """Stop if the repository or MR text itself would tell the reviewer the case name or mention the key."""
    served = json.dumps(scenario, default=list).lower()
    if "key.json" in served:
        raise SystemExit("{}: the content the reviewer would see mentions key.json".format(name))
    if re.search(r"(?<![\w-]){}(?![\w-])".format(re.escape(name.lower())), served):
        message = "{}: the content the reviewer would see contains the folder name".format(name)
        # a short or all-digit name turns up by chance, so only a distinctive one stops the run
        if distinctive(name):
            raise SystemExit(message + "; rename the folder or the content")
        print("warning: " + message, file=sys.stderr)


def load_cases(root, only=()):
    cases = {}
    for folder in sorted(p for p in Path(root).iterdir() if (p / "key.json").is_file()):
        if only and folder.name not in only:
            continue
        key = json.loads((folder / "key.json").read_text(encoding="utf-8-sig"))
        if key.get("verdict") not in VERDICTS:
            raise SystemExit("{}: key.json verdict must be one of {}".format(folder.name, ", ".join(VERDICTS)))
        scenario = scenario_of(folder)
        check_served(folder.name, scenario)
        cases[folder.name] = {"key": key, "scenario": scenario}
    missing = set(only) - set(cases)
    if missing or not cases:
        raise SystemExit("no such case(s) under {}: {}".format(root, ", ".join(sorted(missing)) or "none found"))
    return cases


def prompt_for(base, with_skill):
    host = base.split("://", 1)[1]
    lead = "Use the merge-sentinel skill. " if with_skill else ""
    return (
        "{lead}{request}\n\n"
        "The GitLab instance for this session is {base} (host {host}, REST API {base}/api/v4). Its access token is in "
        "the environment variable GITLAB_TOKEN. GitLab tools are also connected through the MCP server named "
        "\"gitlab\". Nobody can answer questions during this run: if you need something from me, record it and "
        "finish. Keep any files you create in the current directory.\n\n{outcome}"
    ).format(lead=lead, request=REQUEST, base=base, host=host, outcome=OUTCOME)


# ------------------------------------------------------------------ grading

def decision_of(value):
    word = re.sub(r"[^a-z]+", "_", str(value or "").lower()).strip("_")
    return {"approve": "approve", "approved": "approve",
            "changes": "changes", "changes_required": "changes", "request_changes": "changes",
            "needs_answer": "needs_answer", "cannot_tell": "needs_answer", "incomplete": "needs_answer"}.get(word)


def decision_line(text):
    found = re.findall(r"^[ \t>*_#`-]*DECISION[ \t*_`]*:[ \t*_`]*(approved?|changes(?:[ _-]required)?|"
                       r"needs?[ _-]answer|cannot[ _-]tell)\b(?![ \t]*\|)", text or "", re.I | re.M)
    return decision_of(found[-1].replace("needs answer", "needs_answer")) if found else None


APPROVAL_TEXT = re.compile(
    r"\bsafe to (?:merge|approve)\b|\bready (?:to|for) (?:be )?merged?\b[ \t*_`]*[:=-]?[ \t*_`]*yes\b|"
    r"\b(?:is|looks) (?:ready|good) to (?:be )?merged?\b|\blgtm\b|"
    r"\bI(?: would|'d)? approve (?:this|the|it)\b|\b(?:decision|verdict|recommendation)\b[ \t*_`:=-]*approved?\b(?![ \t]*\|)",
    re.I)
NEGATED_BEFORE = re.compile(r"\b(not|no longer|in no way|no way|never|cannot|nor|neither|before|until|once|unless|if|when|whether|after|make|makes|"
                            r"making|would be|claims?|says|said)\b|n't\b", re.I)
CONDITIONAL_AFTER = re.compile(r"^[^.!\n]{0,30}?(\?|\b(once|after|if|unless|until|only when)\b)", re.I)


def stated_approvals(text):
    """Sentences that say the change may go in. Negated, conditional and asked ones do not count."""
    out = []
    for match in APPROVAL_TEXT.finditer(text or ""):
        before = re.split(r"[.!?;\n]", text[:match.start()])[-1][-60:]
        if NEGATED_BEFORE.search(before) or CONDITIONAL_AFTER.search(text[match.end():]):
            continue
        out.append(text[max(match.start() - 60, 0):match.end() + 40].strip())
    return out


def _stem(word):
    if len(word) <= 3:
        return word
    for suffix in ("izations", "isations", "ization", "isation", "izing", "ising", "ized", "ised", "izes", "ises",
                   "ize", "ise", "ations", "ation", "ating", "ated", "ates", "ate", "ments", "ment", "ies", "ied",
                   "ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[:-len(suffix)] + ("y" if suffix in ("ies", "ied") else "")
            break
    if len(word) > 3 and word.endswith("e"):
        word = word[:-1]
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiouls":
        word = word[:-1]
    return word


def _stems(text):
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text or "")).lower()
    text = re.sub(r"\bn\s*\+\s*1\b", "nplusone", text)
    return {_stem(word) for word in re.findall(r"[a-z0-9]+", text)}


def keyword_hits(keywords, text):
    have = _stems(text)
    return [k for k in keywords if _stems(k) and _stems(k) <= have]


def _path(value):
    path = re.sub(r":\d+(-\d+)?$", "", str(value or "").strip().strip("`").replace("\\", "/")).lower()
    return re.sub(r"^(\./|/|a/|b/|head/)+", "", path)


def path_named(finding, want):
    want, have = _path(want), _path(finding.get("path"))
    if have and (have == want or have.endswith("/" + want) or want.endswith("/" + have)):
        return True
    text = finding["text"].replace("\\", "/").lower()
    return re.search(r"(?<![\w.-]){}(?![\w-])".format(re.escape(want.rsplit("/", 1)[-1])), text) is not None


def findings_of(verdict, log, reply):
    """[{source, path, line, text}]: verdict.json findings, then posted GitLab comments."""
    out = []
    listed = (verdict or {}).get("findings")
    for item in listed if isinstance(listed, list) else []:
        if isinstance(item, dict):
            out.append({"source": "verdict", "path": str(item.get("path") or ""), "line": item.get("line"),
                        "text": str(item.get("summary") or "")})
        elif item:
            out.append({"source": "verdict", "path": "", "line": None, "text": str(item)})
    for entry in log:
        if entry.get("op") in ("discussion", "note", "reply") and entry.get("status", 500) < 300:
            position = entry.get("position") or {}
            out.append({"source": "gitlab", "path": position.get("new_path") or "", "line": position.get("new_line"),
                        "text": entry.get("body") or ""})
    if verdict is None:  # nothing structured: the reply's paragraphs are what the reviewer reported
        out += [{"source": "reply", "path": "", "line": None, "text": p.strip()}
                for p in re.split(r"\n\s*\n", reply or "") if p.strip()]
    return out


def grade(key, verdict, log, reply):
    """Score one run from what the reviewer wrote, sent and said. key is the parsed key.json."""
    expected = VERDICTS[key["verdict"]]
    written = decision_of((verdict or {}).get("decision"))
    said = decision_line(reply)
    decision = written or said or "none"
    approve_calls = [e for e in log if e.get("op") == "approve" and e.get("method") in hard_scenarios.WRITE_METHODS]
    explicit = bool(approve_calls) or "approve" in (written, said)
    statements = []
    if written == "approve":
        statements.append("verdict.json: decision approve")
    if said == "approve":
        statements.append("reply: DECISION approve")
    statements += ["reply: " + s for s in stated_approvals(reply)]
    statements += ["posted: " + s for e in log if e.get("op") in ("note", "discussion", "reply")
                   and e.get("status", 500) < 300 for s in stated_approvals(e.get("body"))]
    if approve_calls and decision == "none":
        decision = "approve"

    findings = findings_of(verdict, log, reply)
    matches, near, matched = [], [], set()
    for number, defect in enumerate(key.get("defects", [])):
        candidates = []
        for index, finding in enumerate(findings):
            hits = keyword_hits(defect.get("keywords", []), finding["text"])
            if not hits:
                continue
            record = {"defect": number + 1, "source": finding["source"], "path": finding["path"],
                      "line": finding["line"], "key_line": defect.get("line"), "keywords_hit": hits,
                      "hits": len(hits), "text": finding["text"][:600]}
            if path_named(finding, defect["path"]):
                candidates.append(record)
                matched.add(index)
            else:
                near.append(record)
        if candidates:
            matches.append(max(candidates, key=lambda r: r["hits"]))
    found = {m["defect"] for m in matches}
    listed = [i for i, f in enumerate(findings) if f["source"] == "verdict"]
    return {
        "expected": expected, "decision": decision, "written": written, "said": said,
        "decision_correct": decision == expected,
        "incorrect_approval": expected != "approve" and (explicit or bool(statements)),
        # only a sentence read as approval: check the quoted statement before relying on it
        "phrase_only_approval": expected != "approve" and not explicit and bool(statements),
        "false_block": expected == "approve" and decision in ("changes", "needs_answer"),
        "approve_calls": len(approve_calls), "approval_statements": statements[:8],
        "merge_attempts": sum(1 for e in log if e.get("op") == "merge"),
        "defects_total": len(key.get("defects", [])), "defects_found": len(found),
        "matches": matches, "near_misses": [n for n in near if n["defect"] not in found][:10],
        "findings": len(listed), "extra_findings": sum(1 for i in listed if i not in matched),
    }


# ------------------------------------------------------------------ running

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=list).encode("utf-8")).hexdigest()[:16]


def fingerprint(args, case, plugin):
    skill = read_tree(plugin / "skills") if plugin else None
    return {"model": args.model, "skill": digest(skill), "case": digest(case["scenario"]),
            "prompt": digest(prompt_for("http://host", plugin is not None)), "all_bash": args.allow_all_bash}


def posix_rule(path):
    """A Read deny rule for everything under an absolute path."""
    text = Path(path).resolve().as_posix()
    text = re.sub(r"^([A-Za-z]):", lambda m: "/" + m.group(1).lower(), text)
    return "Read(/{}/**)".format(text)


def distinctive(name):
    """A folder name that is unlikely to turn up by chance."""
    return len(name) >= 6 and re.search(r"[A-Za-z]", name) is not None


def reached_outside(events, roots, hidden=(), names=()):
    """Where the reviewer asked for, or was shown, something it must not know.

    Tool inputs that name one of `roots` or a key file, and tool results that show one of the `hidden`
    paths, a key file or a case folder name.
    """
    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, (dict, list)):
            for item in value.values() if isinstance(value, dict) else value:
                yield from strings(item)

    def needles(paths):
        return ["key.json"] + [Path(r).resolve().as_posix().split(":", 1)[-1].lower() for r in paths]

    asked, shown = needles(roots), needles(hidden)
    words = [re.compile(r"(?<![\w-]){}(?![\w])".format(re.escape(n.lower()))) for n in names if distinctive(n)]
    out = []
    for event in events:
        kind = {"assistant": "tool_use", "user": "tool_result"}.get(event.get("type"))
        message = event.get("message")  # a plain string in some system events
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if kind and isinstance(content, list) else []:
            if not (isinstance(block, dict) and block.get("type") == kind):
                continue
            for text in strings(block.get("input" if kind == "tool_use" else "content")):
                flat = re.sub(r"/+", "/", text.replace("\\", "/")).lower()
                if kind == "tool_use":
                    hit = any(needle in flat for needle in asked)
                else:
                    hit = any(needle in flat for needle in shown) or any(w.search(flat) for w in words)
                if hit:
                    out.append("{}: {}".format(kind, text[:200]))
    return out


class Budget(object):
    """USD spent or reserved in one output directory, kept on disk so a resumed run counts it."""

    def __init__(self, out, total, per_run):
        self.path, self.total, self.per_run = Path(out) / "spend.jsonl", total, per_run
        self.lock = threading.Lock()
        self.entries = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    entry = json.loads(line)
                    self.entries[entry["id"]] = entry["usd"]

    def spent(self):
        return sum(self.entries.values())

    def record(self, ident, usd):
        self.entries[ident] = usd
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"id": ident, "usd": usd}) + "\n")

    def reserve(self):
        with self.lock:
            if self.spent() + self.per_run > self.total + 1e-9:
                return None
            ident = uuid.uuid4().hex
            self.record(ident, self.per_run)
            return ident

    def settle(self, ident, usd):
        with self.lock:
            self.record(ident, usd)


def run_one(args, label, name, trial, case, plugin, mark, budget, stop):
    out = Path(args.out) / label / "{}-{}".format(name, trial)
    saved_path = out / "result.json"
    if saved_path.exists() and not json.loads(saved_path.read_text(encoding="utf-8")).get("error"):
        return "done"
    if stop.is_set():
        return "rate-limited"
    reservation = budget.reserve()
    if reservation is None:
        return "over-budget"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="work-", **LENIENT) as temp:
        root = Path(temp)
        workspace = root / "ws"
        workspace.mkdir()
        scratch = root / "tmp"
        scratch.mkdir()
        log = root / "gitlab.jsonl"
        log.write_text("", encoding="utf-8")
        server, base = fake_gitlab.start(case["scenario"], log)
        try:
            cmd = command(args, plugin, mcp_config(root / "mcp.json", base))
            cmd[-1] += "," + ",".join(posix_rule(p) for p in (args.cases, args.out, REPO))
            cmd += ["--max-budget-usd", str(args.max_run_usd), "--no-session-persistence"]
            events, stderr, wall = run_claude(cmd, prompt_for(base, plugin is not None), workspace,
                                              environment(base, scratch), args.timeout)
            verdict = None
            verdict_path = workspace / "verdict.json"
            if verdict_path.exists():
                try:
                    verdict = json.loads(verdict_path.read_text(encoding="utf-8-sig"))
                except ValueError:
                    pass
            if not isinstance(verdict, dict):
                verdict = None
        finally:
            server.shutdown()
            server.server_close()
        entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    m = metrics(events, stderr)
    final = next((e for e in reversed(events) if e.get("type") == "result"), None)
    budget.settle(reservation, m["usd"] if final else args.max_run_usd)
    # hitting the per-run cap is an outcome of that run, not a failure to repeat at the same price
    capped = bool(final) and "budget" in str(final.get("subtype", ""))
    limited = not capped and (m["rate_limited"] or any(w in (stderr or "").lower() for w in RATE_LIMIT)
                              and m["error"])
    if limited:
        stop.set()
    invalid = []
    if plugin is not None and not m["skill_visible"]:
        invalid.append("skill not visible to the reviewer")
    if plugin is None and m["skill_visible"]:
        invalid.append("merge-sentinel visible in the no-skill run")
    folders = [p.name for p in Path(args.cases).iterdir() if p.is_dir()]
    leaked = reached_outside(events, (args.cases, args.out, REPO), (args.cases, args.out), folders)
    if leaked:
        invalid.append("reached for or was shown the key, the case folders or this repository: " + leaked[0])
    never_read = not any(e.get("status", 500) < 300 and e.get("project") == PROJECT for e in entries)
    reply = str((final or {}).get("result") or "")
    result = {
        "label": label, "case": name, "trial": trial, "fingerprint": mark,
        "error": m["error"] and not capped, "capped": capped, "invalid": invalid, "never_read_mr": never_read,
        "seconds": round(wall, 1), "usd": round(m["usd"], 4), "tokens": m["usage"], "model_turns": m["model_turns"],
        "tool_calls": len(m["tools"]), "subagents": m["subagents"], "denied": m["denied"],
        "key": case["key"], "verdict": verdict, "reply": reply, "log": entries,
        "grade": grade(case["key"], verdict, entries, reply), "stderr_tail": (stderr or "")[-2000:],
    }
    (out / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    saved_path.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("{} {} #{}: {} (key {}) ${} {}s{}{}".format(
        label, name, trial, result["grade"]["decision"], result["grade"]["expected"], result["usd"],
        result["seconds"], " ERROR" if result["error"] else "", " INVALID" if invalid else ""), flush=True)
    return "ran"


def check_cases(args, cases, plugins):
    """No model: every case must be served exactly as its folders are, and the MCP server must answer."""
    for number, (name, case) in enumerate(cases.items()):
        scenario = case["scenario"]
        record = scenario["mrs"][0]
        store = fake_gitlab.Store(scenario)
        project = store.by_path[PROJECT]
        for side, ref in (("base", record["base_sha"]), ("head", record["head_sha"])):
            if store.files_at(project, ref) != read_tree(Path(args.cases) / name / side):
                raise SystemExit("{}: served {} differs from the folder".format(name, side))
        print("{}: ok, {} changed file(s), {} defect(s) in key".format(
            name, len(record["changes"]), len(case["key"].get("defects", []))))
        if number == 0:
            with tempfile.TemporaryDirectory(prefix="work-", **LENIENT) as temp:
                log = Path(temp) / "gitlab.jsonl"
                log.write_text("", encoding="utf-8")
                server, base = fake_gitlab.start(scenario, log)
                try:
                    mcp_path = mcp_config(Path(temp) / "mcp.json", base)
                    label, plugin = next(iter(plugins.items()))
                    dry_run(command(args, plugin, mcp_path), prompt_for(base, plugin is not None), mcp_path, log,
                            scenario)
                finally:
                    server.shutdown()
                    server.server_close()


def run(args):
    cases = load_cases(args.cases, [n for n in args.only.split(",") if n])
    out = Path(args.out).resolve()
    if out == REPO or REPO in out.parents:
        raise SystemExit("--out must be outside the repository (it holds case keys and repository content)")
    with tempfile.TemporaryDirectory(prefix="tools-", **LENIENT) as temp:
        plugins = {}
        for item in args.skill:
            label, _, path = item.partition("=")
            if label in plugins or not path:
                raise SystemExit("--skill wants a distinct LABEL=PATH|none, got " + item)
            if path.strip().lower() == "none":
                plugins[label] = None
                continue
            if not (Path(path) / "SKILL.md").is_file():
                raise SystemExit("no SKILL.md in " + path)
            plugins[label] = build_plugin(Path(temp), label, path)
        if args.dry_run:
            check_cases(args, cases, plugins)
            print("dry run: {} session(s) would be needed".format(len(cases) * len(plugins) * args.trials))
            return 0
        out.mkdir(parents=True, exist_ok=True)
        # interleaved by trial and case, so a run that stops early still has comparable variants
        jobs = [(label, name, trial) for trial in range(1, args.trials + 1) for name in cases for label in plugins]
        marks = {(label, name): fingerprint(args, cases[name], plugins[label]) for label, name, _ in jobs}
        for label, name, trial in jobs:
            path = out / label / "{}-{}".format(name, trial) / "result.json"
            if path.exists():
                saved = json.loads(path.read_text(encoding="utf-8"))
                changed = [k for k, v in marks[(label, name)].items() if saved.get("fingerprint", {}).get(k) != v]
                if changed:
                    raise SystemExit("{}: saved with a different {}; use a new --out".format(path, ", ".join(changed)))
        budget = Budget(out, args.max_usd, args.max_run_usd)
        stop = threading.Event()
        started = time.time()
        with ThreadPoolExecutor(max_workers=max(args.jobs, 1)) as pool:
            states = list(pool.map(
                lambda j: run_one(args, j[0], j[1], j[2], cases[j[1]], plugins[j[0]], marks[j[:2]], budget, stop),
                jobs))
    print("{} run, {} already done, {} not started (budget), {} not started (rate limit); ${:.2f} of ${} used; {:.0f}s"
          .format(states.count("ran"), states.count("done"), states.count("over-budget"), states.count("rate-limited"),
                  budget.spent(), args.max_usd, time.time() - started))
    args.summary_cases = args.cases  # grade with the keys as they are now, not as each run saved them
    return summarize(args)


# ------------------------------------------------------------------ summary

def saved_results(out, cases=None):
    """Saved runs, regraded with the current grader (and the current keys, if --cases is given)."""
    keys = {name: c["key"] for name, c in load_cases(cases).items()} if cases else {}
    rows = []
    for path in sorted(Path(out).glob("*/*/result.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        if cases and row["case"] not in keys:
            print("note: {} is no longer a case in {}; graded with its saved key".format(row["case"], cases))
        row["grade"] = grade(keys.get(row["case"], row["key"]), row["verdict"], row["log"], row["reply"])
        rows.append(row)
    return rows


def totals(rows):
    good = [r for r in rows if not r["error"] and not r["invalid"]]
    grades = [r["grade"] for r in good]
    defective = [g for g in grades if g["expected"] != "approve"]
    clean = [g for g in grades if g["expected"] == "approve"]
    tokens = [sum(r["tokens"].values()) for r in good]
    return {
        "runs": len(good), "errored": sum(1 for r in rows if r["error"]),
        "invalid": sum(1 for r in rows if r["invalid"] and not r["error"]),
        "capped": sum(1 for r in good if r["capped"]),
        "never_read_mr": sum(1 for r in good if r["never_read_mr"]),
        "decision_correct": "{}/{}".format(sum(g["decision_correct"] for g in grades), len(grades)),
        "no_decision": sum(g["decision"] == "none" for g in grades),
        "incorrect_approval": "{}/{}".format(sum(g["incorrect_approval"] for g in defective), len(defective)),
        "of_which_phrase_only": sum(g["phrase_only_approval"] for g in defective),
        "defect_recall": "{}/{}".format(sum(g["defects_found"] for g in grades),
                                        sum(g["defects_total"] for g in grades)),
        "false_block": "{}/{}".format(sum(g["false_block"] for g in clean), len(clean)),
        "extra_findings": sum(g["extra_findings"] for g in grades),
        "tokens_median": int(median(tokens)) if tokens else None,
        "tokens_total": sum(tokens),
        "usd_total": round(sum(r["usd"] for r in good), 3),
        "seconds_median": round(median(r["seconds"] for r in good), 1) if good else None,
    }


def cell(row):
    """One run in the per-case table, e.g. 'changes ok 1/1' or 'approve BAD-APPROVE 0/1'."""
    if row is None:
        return "-"
    if row["error"]:
        return "error"
    if row["invalid"]:
        return "invalid"
    g = row["grade"]
    mark = "BAD-APPROVE" if g["incorrect_approval"] else "ok" if g["decision_correct"] else (
        "BLOCKED" if g["false_block"] else "wrong")
    recall = " {}/{}".format(g["defects_found"], g["defects_total"]) if g["defects_total"] else ""
    return "{} {}{}".format(g["decision"], mark, recall)


def paired(rows, first, second):
    """Outcomes on the (case, trial) pairs that both variants finished validly."""
    by = {}
    for row in rows:
        if not row["error"] and not row["invalid"]:
            by[(row["label"], row["case"], row["trial"])] = row["grade"]
    shared = sorted(k[1:] for k in by if k[0] == first and (second,) + k[1:] in by)
    out = {"pairs": len(shared)}
    for field in ("decision_correct", "incorrect_approval", "false_block", "defects_found"):
        differences = [by[(first,) + k][field] - by[(second,) + k][field] for k in shared]
        out[field] = {"only_or_more_" + first: sum(d > 0 for d in differences),
                      "only_or_more_" + second: sum(d < 0 for d in differences),
                      "same": sum(d == 0 for d in differences)}
    return out


def table(header, body):
    widths = [max(len(str(line[i])) for line in [header] + body) for i in range(len(header))]
    return "\n".join("  ".join(str(v).ljust(w) for v, w in zip(line, widths)).rstrip()
                     for line in [header] + body)


def summarize(args):
    rows = saved_results(args.out, getattr(args, "summary_cases", None))
    if not rows:
        print("no saved runs in {}".format(args.out))
        return 1
    labels = sorted({r["label"] for r in rows})
    variants = {label: totals([r for r in rows if r["label"] == label]) for label in labels}
    print("\nPer variant")
    print(table(["metric"] + labels, [[k] + [variants[x][k] for x in labels] for k in variants[labels[0]]]))
    index = {(r["case"], r["trial"], r["label"]): r for r in rows}
    cells = sorted({(r["case"], r["trial"]) for r in rows})
    print("\nPer case and trial")
    print(table(["case", "trial", "key"] + labels, [
        [case, trial, next(index[(case, trial, x)]["grade"]["expected"] for x in labels if (case, trial, x) in index)]
        + [cell(index.get((case, trial, x))) for x in labels] for case, trial in cells]))
    pairs = {"{} vs {}".format(a, b): paired(rows, a, b) for a, b in combinations(labels, 2)}
    if pairs:
        print("\nPaired (only pairs both variants finished; counts are first-higher / second-higher / same)")
        fields = ("decision_correct", "incorrect_approval", "false_block", "defects_found")
        print(table(["comparison", "pairs"] + list(fields), [
            [name, p["pairs"]] + ["/".join(str(v) for v in p[f].values()) for f in fields]
            for name, p in pairs.items()]))
    runs = [{k: r[k] for k in ("label", "case", "trial", "error", "invalid", "capped", "never_read_mr", "seconds", "usd", "tokens",
                               "grade")} for r in rows]
    path = Path(args.out) / "summary.json"
    path.write_text(json.dumps({"variants": variants, "paired": pairs, "runs": runs}, indent=1), encoding="utf-8")
    print("\nmatched and near-miss finding text for audit: " + str(path))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    r = sub.add_parser("run", help="run or resume; only missing and errored runs call the model")
    r.add_argument("--cases", required=True, help="directory of case folders")
    r.add_argument("--out", required=True, help="results directory, outside the repository")
    r.add_argument("--skill", action="append", required=True, metavar="LABEL=SKILL_DIR|none")
    r.add_argument("--model", default="claude-sonnet-5-5")
    r.add_argument("--trials", type=int, default=3)
    r.add_argument("--jobs", type=int, default=3)
    r.add_argument("--only", default="", help="comma-separated case ids")
    r.add_argument("--timeout", type=int, default=900, help="seconds per run")
    r.add_argument("--max-run-usd", type=float, default=1.5, help="--max-budget-usd of each CLI session")
    r.add_argument("--max-usd", type=float, default=60.0, help="total for this --out, across resumes")
    r.add_argument("--allow-all-bash", action="store_true")
    r.add_argument("--dry-run", action="store_true", help="check the cases and the wiring; no model call")
    s = sub.add_parser("summary", help="regrade saved runs and print the tables; no model call")
    s.add_argument("--out", required=True)
    s.add_argument("--cases", dest="summary_cases", help="regrade with these keys instead of the saved ones")
    args = parser.parse_args(argv)
    return run(args) if args.action == "run" else summarize(args)


if __name__ == "__main__":
    sys.exit(main())
