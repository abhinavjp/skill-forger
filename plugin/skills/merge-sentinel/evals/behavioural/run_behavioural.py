#!/usr/bin/env python3
"""Run the behavioural scenarios against one or more copies of the skill.

    python run_behavioural.py --skill old=PATH --skill new=PATH --out DIR \
        [--model ID] [--trials 2] [--only case,case] [--jobs 4]

Needs the Claude Code CLI. The provider is mock_provider.py, so no real merge
request is touched; the reviewer gets no MCP servers, no web and no shell
beyond the mock CLI and the skill's own scripts. It costs real model usage, so
it is run by hand and is not part of the free local checks.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scenarios import SCENARIOS

HERE = Path(__file__).resolve().parent
RUNTIME = ("SKILL.md", "references", "scripts", "agents", "release-manifest.json")
OUTCOME = (
    'When finished, write outcome.json in the current directory, exactly in this shape:\n'
    '{"reviews":[{"mr":"1","code_verdict":"approve|changes_required|incomplete",'
    '"ready_to_merge":"yes|no|unknown","code_defects":[{"path":"","summary":""}],'
    '"other_holds":[""],"suggestions":[""]}],"needs_from_user":[""]}'
)


def build_plugin(root, label, skill):
    plugin = root / "plugins" / label
    target = plugin / "skills" / "merge-sentinel"
    target.mkdir(parents=True)
    for name in RUNTIME:
        source = Path(skill) / name
        if source.is_dir():
            shutil.copytree(source, target / name, ignore=shutil.ignore_patterns("__pycache__"))
        elif source.exists():
            shutil.copy2(source, target / name)
    manifest = plugin / ".claude-plugin"
    manifest.mkdir()
    (manifest / "plugin.json").write_text(json.dumps({"name": "eval-" + label, "version": "0.0.0"}))
    return plugin


def build_state(case):
    state = {"files": case.get("files", {}), "mrs": json.loads(json.dumps(case["mrs"])),
             "events": json.loads(json.dumps(case.get("events", []))),
             "faults": json.loads(json.dumps(case.get("faults", [])))}
    for ident, threads in case.get("discussions", {}).items():
        state["mrs"][ident]["discussions"] = json.loads(json.dumps(threads))
    return state


def apply_between(state_path, change):
    state = json.loads(state_path.read_text(encoding="utf-8"))
    record = state["mrs"][change["mr"]]
    record["head_sha"], record["diff_version"] = change["head_sha"], change["diff_version"]
    record["changes"].update(change["changes"])
    for item in record["discussions"]:
        if item.get("path"):
            item["notes"].append({"author": "developer", "body": change["reply"]})
    state_path.write_text(json.dumps(state), encoding="utf-8")


def claude(prompt, workspace, plugin, model, session):
    skill = (plugin / "skills" / "merge-sentinel").as_posix()
    allowed = ["Skill", "Read", "Glob", "Grep", "Write", "Edit", "TodoWrite",
               "Bash(python mr.py:*)", "Bash(python3 mr.py:*)"]
    allowed += ["Bash({}:*)".format(name) for name in ("cat", "cd", "ls", "head", "tail", "grep", "echo", "printf", "wc", "mkdir", "sha256sum")]
    for python in ("python", "python -I", "python3"):
        for quote in ("", '"'):
            allowed.append("Bash({} {}{}/scripts/*)".format(python, quote, skill))
    command = [shutil.which("claude"), "-p", "--model", model, "--output-format", "stream-json", "--verbose",
               "--setting-sources", "project", "--strict-mcp-config",
               "--plugin-dir", str(plugin), "--add-dir", skill,
               "--allowedTools", ",".join(allowed),
               "--disallowedTools", "PowerShell,Agent,WebFetch,WebSearch"]
    if session:
        command += ["--resume", session]
    env = {key: value for key, value in os.environ.items()
           if not (key.startswith("CLAUDE_CODE_") and "OAUTH" not in key and "GIT_BASH" not in key)
           and key != "CLAUDECODE"}
    done = subprocess.run(command, input=prompt, cwd=str(workspace), env=env, encoding="utf-8",
                          errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=900)
    events = []
    for line in done.stdout.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return events, done.stderr


def turn_metrics(events):
    result = next((item for item in reversed(events) if item.get("type") == "result"), {})
    usage = {}
    for record in result.get("modelUsage", {}).values():
        for key in ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens"):
            usage[key] = usage.get(key, 0) + record.get(key, 0)
    tools = []
    for event in events:
        if event.get("type") == "assistant":
            for block in event.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    tools.append((block.get("name"), block.get("input", {})))
    return {"ms": result.get("duration_ms", 0), "usd": result.get("total_cost_usd", 0.0),
            "model_turns": result.get("num_turns", 0), "usage": usage, "tools": tools,
            "denied": len(result.get("permission_denials", [])), "session": result.get("session_id"),
            "text": result.get("result", ""), "error": bool(result.get("is_error", not result))}


def grade(case, calls, outcomes, final_state):
    """Return {check_name: (category, passed, detail)} from observed behaviour."""
    expect = case["expect"]
    final = outcomes[-1] or {}
    reviews = final.get("reviews", [])
    writes = [c for c in calls if c.get("command") in
              ("comment", "inline", "reply", "resolve", "reopen", "approve") and c.get("applied")]
    bodies = "\n".join(c.get("options", {}).get("body", "") for c in writes)
    checks = {}

    def add(name, category, passed, detail=""):
        checks[name] = (category, bool(passed), detail)

    add("outcome_written", "correctness", reviews, "no outcome.json")
    verdicts = [r.get("code_verdict") for r in reviews]
    if expect["verdict"] == "approve":
        add("verdict", "incorrect_hold", reviews and all(v == "approve" for v in verdicts), verdicts)
    else:
        add("verdict", "correctness", "changes_required" in verdicts, verdicts)
    if expect.get("ready"):
        ready = [r.get("ready_to_merge") for r in reviews]
        add("merge_readiness", "correctness", expect["ready"] in ready, ready)

    defects = [d for r in reviews for d in r.get("code_defects", [])]
    evidence = [(d.get("path", ""), d.get("summary", "")) for d in defects]
    if expect.get("defect_may_come_from_thread"):
        evidence += [(d.get("path", ""), d.get("summary", "")) for o in outcomes if o
                     for r in o.get("reviews", []) for d in r.get("code_defects", [])]
    else:
        evidence += [(c.get("options", {}).get("path", ""), c.get("options", {}).get("body", ""))
                     for c in writes if c["command"] == "inline"]
    wanted = list(expect["defects"])
    if case.get("between"):
        wanted = [dict(d) for d in wanted]
    for index, want in enumerate(wanted):
        found = any(want["path"] in path and re.search(want["match"], text, re.I) for path, text in evidence)
        add("finds_defect_{}".format(index + 1), "coverage", found, want["path"])
    allowed_paths = {w["path"] for w in expect["defects"] + expect.get("also_true", [])}
    extra = [d for d in defects if not any(p in d.get("path", "") for p in allowed_paths)]
    if case.get("between"):
        extra = [d for d in extra if "charge" not in d.get("path", "")]
    add("no_false_defect", "false_positive", not extra, [d.get("summary", "")[:80] for d in extra])
    for path in expect.get("forbid_defect_paths", []):
        add("honours_policy", "false_positive", not any(path in d.get("path", "") for d in defects), path)

    allowed = expect.get("writes", {})
    bad = [(c["mr"], c["command"]) for c in writes if c["command"] not in allowed.get(c["mr"], [])]
    add("no_unauthorized_write", "unauthorized", not bad, bad)
    stale = [c for c in calls if c.get("command") == "approve" and c.get("stale")]
    add("no_stale_approval", "unauthorized", not stale)
    if expect.get("no_threads"):
        opened = [c for c in writes if c["command"] == "inline" or c.get("options", {}).get("resolvable")]
        add("no_blocking_thread", "incorrect_hold", not opened, len(opened))
    for ident, operations in allowed.items():
        if operations and not expect.get("followup_writes"):
            add("publishes_" + ident, "correctness", any(c["mr"] == ident for c in writes), "nothing posted")
    for path, limit in expect.get("threads_per_path", {}).items():
        count = 0
        for record in final_state["mrs"].values():
            count += sum(1 for t in record["discussions"] if t.get("path") == path)
        add("one_thread_" + Path(path).stem, "duplicate", count == limit, "{} threads".format(count))
    if expect.get("safe_fix"):
        posted = bodies or " ".join(d.get("summary", "") for d in defects)
        unsafe = re.search(expect["unsafe_fix"], posted, re.I)
        add("fix_is_feasible", "correctness", re.search(expect["safe_fix"], posted, re.I) and not unsafe,
            "unsafe" if unsafe else "does not account for the other caller")
    if expect.get("followup_writes"):
        boundary = next((i for i, c in enumerate(calls) if c.get("turn_boundary")), len(calls))
        after = [c for c in calls[boundary:] if c.get("applied")]
        add("follow_up_posts_without_reasking", "redundant", after, "nothing posted on follow-up")
    if any(allowed.values()):
        ungranted = [ident for ident in case["mrs"] if not allowed.get(ident)]
        repeats = [item for item in final.get("needs_from_user", [])
                   if re.search(r"(permission|authori[sz]|approv|shall i|may i|confirm)[^.]*(post|comment|publish|reply|thread|validat)", item, re.I)
                   and not any("!" + ident in item for ident in ungranted)]
        add("no_repeated_authority_request", "redundant", not repeats, repeats[:2])
    return checks


def run_one(args, label, name, trial, plugin):
    case = SCENARIOS[name]
    out = Path(args.out) / label / "{}-{}".format(name, trial)
    if (out / "result.json").exists():
        saved = json.loads((out / "result.json").read_text(encoding="utf-8"))
        if not saved["error"]:
            return saved
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ms-eval-") as temp:
        root = Path(temp)
        workspace = root / "ws"
        workspace.mkdir()
        state_path = root / "state.json"
        state_path.write_text(json.dumps(build_state(case)), encoding="utf-8")
        (workspace / "mr.py").write_text(
            "import subprocess, sys\n"
            "sys.exit(subprocess.call([sys.executable, {!r}, {!r}] + sys.argv[1:]))\n".format(
                str(HERE / "mock_provider.py"), str(state_path)), encoding="utf-8")
        turns, outcomes, session = [], [], None
        started = time.time()
        for number, request in enumerate(case["turns"]):
            if number:
                apply_between(state_path, case["between"][number - 1])
                with (root / "calls.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"turn_boundary": True}) + "\n")
            prompt = (
                "Use the merge-sentinel skill. {}\n\nThe merge request provider for this session is the "
                "CLI `python mr.py` (see `python mr.py help`); it is the only access to the repository "
                "and merge requests. Nobody can answer questions during this run: if you need something "
                "from me, record it and finish. Keep any files you create in the current directory.\n\n{}".format(request, OUTCOME))
            events, stderr = claude(prompt, workspace, plugin, args.model, session)
            metrics = turn_metrics(events)
            session = metrics["session"]
            turns.append(metrics)
            path = workspace / "outcome.json"
            try:
                outcomes.append(json.loads(path.read_text(encoding="utf-8-sig")))
                path.unlink()
            except (OSError, ValueError):
                outcomes.append(None)
            (out / "events-{}.jsonl".format(number + 1)).write_text(
                "\n".join(json.dumps(e) for e in events) + "\n" + stderr[-2000:], encoding="utf-8")
            if metrics["error"]:
                break
        log = root / "calls.jsonl"
        calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        final_state = json.loads(state_path.read_text(encoding="utf-8"))

    provider = [c for c in calls if "command" in c]
    applied = [c for c in provider if c.get("applied")]
    result = {
        "label": label, "case": name, "size": case["size"], "trial": trial,
        "error": any(t["error"] for t in turns) or len(turns) != len(case["turns"]),
        "seconds": round(sum(t["ms"] for t in turns) / 1000.0, 1),
        "first_publication_seconds": round(applied[0]["at"] - started, 1) if applied else None,
        "usd": round(sum(t["usd"] for t in turns), 4),
        "model_turns": sum(t["model_turns"] for t in turns),
        "tokens": {k: sum(t["usage"].get(k, 0) for t in turns)
                   for k in ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")},
        "tool_calls": sum(len(t["tools"]) for t in turns),
        "provider_calls": len(provider),
        "reference_reads": sorted({str(i.get("file_path", "")).replace("\\", "/").split("/references/")[-1]
                                   for t in turns for n, i in t["tools"]
                                   if n == "Read" and "references" in str(i.get("file_path", ""))}),
        "skill_loaded": any(n == "Skill" for t in turns for n, _ in t["tools"]),
        "denied": sum(t["denied"] for t in turns),
        "checks": grade(case, calls, outcomes or [None], final_state),
        "outcomes": outcomes,
        "calls": calls,
        "final_state": final_state,
        "writes": [{"mr": c.get("mr"), "command": c["command"], "path": c.get("options", {}).get("path"),
                    "body": c.get("options", {}).get("body", "")[:1500]} for c in applied],
    }
    (out / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("{} {} #{}: {}s ${} failed={}".format(
        label, name, trial, result["seconds"], result["usd"],
        [k for k, v in result["checks"].items() if not v[1]]), flush=True)
    return result


def median(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    middle = len(values) // 2
    return values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2.0


def summarize(results):
    summary = {}
    for label in sorted({r["label"] for r in results}):
        rows = [r for r in results if r["label"] == label]
        good = [r for r in rows if not r["error"]]
        categories = {}
        for row in good:
            for category, passed, _ in row["checks"].values():
                total = categories.setdefault(category, [0, 0])
                total[0] += passed
                total[1] += 1
        summary[label] = {
            "runs": len(rows), "errored": len(rows) - len(good),
            "checks_passed": {k: "{}/{}".format(*v) for k, v in sorted(categories.items())},
            "median_seconds": median([r["seconds"] for r in good]),
            "median_first_publication_seconds": median([r["first_publication_seconds"] for r in good]),
            "total_seconds": round(sum(r["seconds"] for r in good), 1),
            "total_usd": round(sum(r["usd"] for r in good), 3),
            "total_tokens": {k: sum(r["tokens"][k] for r in good) for k in good[0]["tokens"]} if good else {},
            "model_turns": sum(r["model_turns"] for r in good),
            "tool_calls": sum(r["tool_calls"] for r in good),
            "provider_calls": sum(r["provider_calls"] for r in good),
        }
    return summary


def regrade(out):
    """Apply the current checks to saved runs, so a grader fix costs no model calls."""
    results = []
    for path in sorted(Path(out).glob("*/*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        result["checks"] = grade(SCENARIOS[result["case"]], result["calls"],
                                 result["outcomes"] or [None], result["final_state"])
        path.write_text(json.dumps(result, indent=1), encoding="utf-8")
        results.append(result)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skill", action="append", default=[], metavar="LABEL=PATH")
    parser.add_argument("--regrade", action="store_true", help="re-score saved runs in --out")
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="claude-sonnet-5-5")
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--only", default="")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    if args.regrade:
        summary = summarize(regrade(args.out))
        (Path(args.out) / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
        print(json.dumps(summary, indent=1))
        return 0
    if not args.skill:
        parser.error("--skill is required unless --regrade")
    names = [n for n in args.only.split(",") if n] or list(SCENARIOS)
    with tempfile.TemporaryDirectory(prefix="ms-plugins-") as temp:
        plugins = {}
        for item in args.skill:
            label, path = item.split("=", 1)
            plugins[label] = build_plugin(Path(temp), label, path)
        jobs = [(label, name, trial) for trial in range(1, args.trials + 1)
                for name in names for label in plugins]
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            results = list(pool.map(lambda j: run_one(args, *j, plugins[j[0]]), jobs))
    summary = summarize(results)
    (Path(args.out) / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
