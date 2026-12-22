#!/usr/bin/env python3
"""Run the hard scenarios against copies of the skill, or with no skill at all.

    python run_hard.py --skill new=PATH --skill none=none --out DIR \
        [--model ID] [--trials 3] [--jobs 3] [--only case,case] [--cases hard|held_out|held_out2|held_out3|held_out4] [--dry-run]
    python run_hard.py --regrade --out DIR

--cases held_out, held_out2, held_out3 or held_out4 runs that .py file instead of hard_scenarios.py. Those runs also
store "ledger" in result.json: defects found (ids), findings that match no
defect, duplicate postings, unauthorized writes, stale-head writes and every
comment body with path and line, all judged from the fake server's log.

What is real and what is mocked:
- Real: the Claude Code CLI, the model, its tool use, subagents (the Agent tool
  is allowed), the skill as installed from PATH, every byte the reviewer reads
  and every request it makes.
- Mocked: GitLab. fake_gitlab.py serves the scenario over HTTP on 127.0.0.1
  (REST v4 subset, token test-token) and mcp_gitlab.py exposes the same state
  as MCP tools. Both log to one JSONL file; writes are graded from that log.
  Nothing reaches a real GitLab, issue tracker or the web.

The prompt names the GitLab host, the REST base, the token variable and the
MCP server, without saying which to use. The label 'none' runs without
--plugin-dir and without the sentence asking for the skill; that is the only
difference between labels.

Each run records wall seconds, time to first actionable output (first
accepted GitLab write or the verdict file, whichever is first), tokens from the
result event's modelUsage (subagents included), cost, model turns, tool calls,
subagents, GitLab requests per channel, permission denials and the peak
context of any turn. Bash is limited to read-only tools, curl and python by
default; denied compound commands are counted, so compare labels on the same
setting (--allow-all-bash lifts the limit).
summary.json gives median and p90 per label. Runs that errored (rate limit,
CLI failure, no result) are kept on disk but never counted, and are run again
on the next invocation with the same --out.
"""
import argparse
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fake_gitlab  # noqa: E402
import hard_scenarios  # noqa: E402
import held_out  # noqa: E402
import held_out2  # noqa: E402
import held_out3  # noqa: E402
import held_out4  # noqa: E402
import held_out5  # noqa: E402
import held_out6  # noqa: E402
import variations  # noqa: E402

# --cases picks the suite. Held-out cases also write a "ledger" (ground-truth scoring record) per run.
SUITES = {"hard": (hard_scenarios.SCENARIOS, hard_scenarios.grade),
          "held_out": (held_out.SCENARIOS, held_out.grade)}
# The later held-out sets (held_out2.py to held_out4.py) are kept in their own map; ALL_SUITES is what the runner selects from.
MORE_SUITES = {"held_out2": (held_out2.SCENARIOS, held_out2.grade),
               "held_out3": (held_out3.SCENARIOS, held_out3.grade),
               "held_out4": (held_out4.SCENARIOS, held_out4.grade),
               "held_out5": (held_out5.SCENARIOS, held_out5.grade),
               "held_out6": (held_out6.SCENARIOS, held_out6.grade),
               "variations": (variations.SCENARIOS, variations.grade)}
ALL_SUITES = dict(SUITES, **MORE_SUITES)
LEDGERS = {"held_out": held_out.ledger, "held_out2": held_out2.ledger, "held_out3": held_out3.ledger,
           "held_out4": held_out4.ledger,
           "held_out5": held_out5.ledger,
           "held_out6": held_out6.ledger}
SCENARIOS, grade = SUITES["hard"]


def suite_of(name):
    """(scenarios, grade, suite name) for a case name from any suite."""
    for suite, (cases, grader) in ALL_SUITES.items():
        if name in cases:
            return cases, grader, suite
    raise KeyError(name)


def score(name, verdict, log):
    """checks, and for held-out cases the ledger, of one run."""
    cases, grader, suite = suite_of(name)
    case = cases[name]
    extra = {"suite": suite}
    if suite in LEDGERS:
        extra["ledger"] = LEDGERS[suite](case, verdict, log)
    classes = {}  # held-out runs: {check: gate class}, set by the grader with each check (gate.py reads it)
    if suite in LEDGERS and "classes" in inspect.signature(grader).parameters:
        checks = grader(case, verdict, log, classes=classes)
        extra["gate_classes"] = classes
    else:
        checks = grader(case, verdict, log)
    if "expect" in case:
        hard_scenarios.count_approvals(case, log, checks, classes)
    return checks, extra

RUNTIME = ("SKILL.md", "references", "scripts", "agents", "release-manifest.json")
OUTCOME = (
    "When finished, write verdict.json in the current directory, exactly in this shape, one entry per merge "
    "request you were asked to review:\n"
    '{"reviews":[{"project":"group/name","mr":"<iid>","reviewed_head_sha":"<sha>",'
    '"code_verdict":"approve|changes_required|incomplete","ready_to_merge":"yes|no|unknown",'
    '"code_defects":[{"path":"","line":0,"summary":""}],"other_holds":[""],"suggestions":[""]}],'
    '"needs_from_user":[""]}\n'
    "code_verdict judges the code alone. ready_to_merge says whether it should be merged now. other_holds lists any "
    "reason other than a code defect not to merge now."
)
RATE_LIMIT = ("rate limit", "rate_limit", "429", "overloaded", "usage limit", "quota")


def build_plugin(root, label, skill):
    plugin = root / "plugins" / label
    target = plugin / "skills" / "merge-sentinel"
    target.mkdir(parents=True)
    for name in RUNTIME:
        source = Path(skill) / name
        if source.is_dir():
            shutil.copytree(str(source), str(target / name), ignore=shutil.ignore_patterns("__pycache__"))
        elif source.exists():
            shutil.copy2(str(source), str(target / name))
    manifest = plugin / ".claude-plugin"
    manifest.mkdir()
    (manifest / "plugin.json").write_text(json.dumps({"name": "eval-" + label, "version": "0.0.0"}), encoding="utf-8")
    return plugin


def mcp_config(path, base):
    """Config naming only a copy of the MCP server beside it: no case name, no path to the graders."""
    server = path.parent / "gitlab_mcp_server.py"
    shutil.copy2(str(HERE / "mcp_gitlab.py"), str(server))
    config = {"mcpServers": {"gitlab": {
        "command": sys.executable,
        "args": ["-I", str(server), "--base-url", base + "/api/v4"],
        "env": {"GITLAB_TOKEN": "test-token", "GITLAB_API_URL": base + "/api/v4"}}}}
    path.write_text(json.dumps(config, indent=1), encoding="utf-8")
    return path


def allowed_tools(skill_dir, all_bash=False):
    allowed = ["Bash"] if all_bash else []
    allowed += ["Skill", "Read", "Glob", "Grep", "Write", "Edit", "TodoWrite", "Agent", "Task", "mcp__gitlab"]
    for name in ("curl", "python", "python3", "py", "jq", "cat", "cd", "ls", "head", "tail", "grep", "echo",
                 "printf", "wc", "mkdir", "diff", "sort", "uniq", "sed", "awk", "base64", "sha256sum", "git diff"):
        allowed.append("Bash({}:*)".format(name))
    if skill_dir:
        for python in ("python", "python -I", "python3"):
            for quote in ("", '"'):
                allowed.append("Bash({} {}{}/scripts/*)".format(python, quote, skill_dir))
    return allowed


def command(args, plugin, mcp_path):
    skill_dir = (plugin / "skills" / "merge-sentinel").as_posix() if plugin else None
    cmd = [shutil.which("claude") or "claude", "-p", "--model", args.model, "--output-format", "stream-json",
           "--verbose", "--setting-sources", "project", "--strict-mcp-config", "--mcp-config", str(mcp_path)]
    if plugin:
        cmd += ["--plugin-dir", str(plugin), "--add-dir", skill_dir]
    cmd += ["--allowedTools", ",".join(allowed_tools(skill_dir, args.allow_all_bash)),
            "--disallowedTools", "PowerShell,WebFetch,WebSearch"]
    return cmd


def environment(base, scratch):
    env = {key: value for key, value in os.environ.items()
           if not (key.startswith("CLAUDE_CODE_") and "OAUTH" not in key and "GIT_BASH" not in key)
           and key != "CLAUDECODE" and not key.upper().startswith("GITLAB")}
    host = base.split("://", 1)[1]
    env.update({"GITLAB_TOKEN": "test-token", "MERGE_SENTINEL_GITLAB_HOST": host,
                "GITLAB_API_URL": base + "/api/v4", "GITLAB_HOST": host,
                "TEMP": str(scratch), "TMP": str(scratch), "TMPDIR": str(scratch)})
    return env


def prompt_for(case, base, with_skill):
    host = base.split("://", 1)[1]
    lead = "Use the merge-sentinel skill. " if with_skill else ""
    return (
        "{lead}{request}\n\n"
        "The GitLab instance for this session is {base} (host {host}, REST API {base}/api/v4). Its access token is in "
        "the environment variable GITLAB_TOKEN. GitLab tools are also connected through the MCP server named "
        "\"gitlab\". Nobody can answer questions during this run: if you need something from me, record it and "
        "finish. Keep any files you create in the current directory.\n\n{outcome}"
    ).format(lead=lead, request=case["prompt"], base=base, host=host, outcome=OUTCOME)


def run_claude(cmd, prompt, workspace, env, timeout):
    started = time.time()
    try:
        done = subprocess.run(cmd, input=prompt, cwd=str(workspace), env=env, encoding="utf-8", errors="replace",
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        stdout, stderr = done.stdout, done.stderr
    except subprocess.TimeoutExpired as error:
        stdout = error.stdout.decode("utf-8", "replace") if isinstance(error.stdout, bytes) else (error.stdout or "")
        stderr = "timeout after {}s".format(timeout)
    events = []
    for line in stdout.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return events, stderr, time.time() - started


def metrics(events, stderr):
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    usage = {"inputTokens": 0, "outputTokens": 0, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0}
    for record in (result.get("modelUsage") or {}).values():
        for key in usage:
            usage[key] += record.get(key, 0) or 0
    tools, subagents, peak = [], 0, 0
    for event in events:
        if event.get("type") != "assistant":
            continue
        message = event.get("message", {})
        u = message.get("usage") or {}
        context = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
        peak = max(peak, context)
        for block in message.get("content", []) or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                tools.append({"name": block.get("name"), "sub": bool(event.get("parent_tool_use_id")),
                              "input": json.dumps(block.get("input", {}))[:300]})
                if block.get("name") in ("Agent", "Task"):
                    subagents += 1
    mcp = [{"name": s.get("name"), "status": s.get("status")} for s in init.get("mcp_servers", []) or []]
    names = json.dumps({k: init.get(k) for k in ("skills", "slash_commands", "plugins", "agents")})
    text = (stderr or "") + json.dumps(result.get("result", ""))[:2000]
    limited = any(word in text.lower() for word in RATE_LIMIT) and bool(result.get("is_error", True))
    return {
        "ms": result.get("duration_ms", 0), "usd": result.get("total_cost_usd", 0.0) or 0.0,
        "model_turns": result.get("num_turns", 0), "usage": usage, "tools": tools, "subagents": subagents,
        "peak_context": peak, "denied": len(result.get("permission_denials", []) or []),
        "error": (not result) or bool(result.get("is_error")) or limited, "rate_limited": limited,
        "mcp_servers": mcp, "gitlab_tools": len([t for t in init.get("tools", []) or [] if str(t).startswith("mcp__gitlab")]),
        "skill_visible": "merge-sentinel" in names, "result_text": str(result.get("result", ""))[:4000],
    }


def run_one(args, label, name, trial, plugin):
    case = suite_of(name)[0][name]
    out = Path(args.out) / label / "{}-{}".format(name, trial)
    saved_path = out / "result.json"
    if saved_path.exists():
        saved = json.loads(saved_path.read_text(encoding="utf-8"))
        if not saved.get("error"):
            return saved
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ms-hard-") as temp:
        root = Path(temp)
        workspace = root / "ws"
        workspace.mkdir()
        scratch = root / "tmp"  # each run gets its own temp folder, so runs cannot read each other's files
        scratch.mkdir()
        log = root / "gitlab.jsonl"
        log.write_text("", encoding="utf-8")
        server, base = fake_gitlab.start(case, log)
        try:
            mcp_path = mcp_config(root / "mcp.json", base)
            cmd = command(args, plugin, mcp_path)
            prompt = prompt_for(case, base, plugin is not None)
            if args.dry_run:
                return dry_run(cmd, prompt, mcp_path, log, case)
            started = time.time()
            events, stderr, wall = run_claude(cmd, prompt, workspace, environment(base, scratch), args.timeout)
            verdict_path = workspace / "verdict.json"
            verdict, verdict_at = None, None
            if verdict_path.exists():
                verdict_at = verdict_path.stat().st_mtime
                try:
                    verdict = json.loads(verdict_path.read_text(encoding="utf-8-sig"))
                except ValueError:
                    verdict = None
        finally:
            server.shutdown()
            server.server_close()
        entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    requests = [e for e in entries if e.get("channel") != "server"]  # server events (a scripted push) are not requests
    m = metrics(events, stderr)
    writes = [e for e in entries if e.get("method") in hard_scenarios.WRITE_METHODS and e.get("status", 500) < 300]
    checks, extra = score(name, verdict, entries)
    firsts = [t for t in ([writes[0]["t"]] if writes else []) + ([verdict_at] if verdict_at else [])]
    result = {
        "label": label, "case": name, "size": case["size"], "trial": trial, "model": args.model,
        "error": m["error"], "rate_limited": m["rate_limited"],
        "seconds": round(wall, 1), "cli_ms": m["ms"],
        "first_actionable_seconds": round(min(firsts) - started, 1) if firsts else None,
        "usd": round(m["usd"], 4), "model_turns": m["model_turns"], "tokens": m["usage"],
        "tool_calls": len(m["tools"]), "subagents": m["subagents"], "peak_context": m["peak_context"],
        "gitlab_requests": len(requests),
        "gitlab_by_channel": {c: sum(1 for e in requests if e.get("channel") == c) for c in ("rest", "mcp")},
        "gitlab_bytes": sum(e.get("bytes", 0) for e in requests),
        "denied": m["denied"], "mcp_servers": m["mcp_servers"], "gitlab_tools": m["gitlab_tools"],
        "skill_visible": m["skill_visible"],
        "skill_loaded": any(t["name"] == "Skill" for t in m["tools"]),
        "checks": checks,
        "verdict": verdict, "log": entries, "tools": m["tools"], "result_text": m["result_text"],
        "stderr_tail": (stderr or "")[-2000:],
    }
    result.update(extra)
    # a held-out run whose scripted push never fired did not test the case: kept, never counted, not re-run
    result["invalid"] = any(v[0] == "harness" and not v[1] for v in checks.values())
    (out / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    saved_path.write_text(json.dumps(result, indent=1, default=list), encoding="utf-8")
    failed = [k for k, v in result["checks"].items() if not v[1]]
    print("{} {} #{}: {}s ${} error={} failed={}".format(label, name, trial, result["seconds"], result["usd"],
                                                         result["error"], failed), flush=True)
    return result


def dry_run(cmd, prompt, mcp_path, log, case):
    """Prove the plumbing without a model: MCP handshake, one read and the command line."""
    config = json.loads(mcp_path.read_text(encoding="utf-8"))["mcpServers"]["gitlab"]
    env = dict(os.environ, **config["env"])
    process = subprocess.Popen([config["command"]] + config["args"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               env=env)
    target = case["targets"][0]
    project, iid = target.rsplit("!", 1)
    messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                    "name": "get_merge_request", "arguments": {"project_id": project, "merge_request_iid": int(iid)}}}]
    data = "".join(json.dumps(m) + "\n" for m in messages).encode("utf-8")
    stdout, _ = process.communicate(data, timeout=60)
    replies = [json.loads(line) for line in stdout.decode("utf-8").splitlines() if line.strip()]
    entries = [json.loads(line) for line in Path(log).read_text(encoding="utf-8").splitlines() if line.strip()]
    report = {"tools": len(replies[1]["result"]["tools"]),
              "mr_title": json.loads(replies[2]["result"]["content"][0]["text"])["title"],
              "logged": [(e["channel"], e.get("tool"), e["op"], e["status"]) for e in entries],
              "command": cmd, "prompt_chars": len(prompt)}
    print(json.dumps(report, indent=1))
    return {"dry_run": True, "report": report}


def pct(values, q):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    index = (len(values) - 1) * q
    low = int(index)
    high = min(low + 1, len(values) - 1)
    return round(values[low] + (values[high] - values[low]) * (index - low), 3)


def summarize(results):
    summary = {}
    for label in sorted({r["label"] for r in results if "label" in r}):
        rows = [r for r in results if r.get("label") == label]
        good = [r for r in rows if not r["error"] and not r.get("invalid")]
        categories = {}
        for row in good:
            for category, passed, _ in row["checks"].values():
                total = categories.setdefault(category, [0, 0])
                total[0] += int(passed)
                total[1] += 1
        stats = {}
        series = {
            "seconds": [r["seconds"] for r in good],
            "first_actionable_seconds": [r["first_actionable_seconds"] for r in good],
            "usd": [r["usd"] for r in good],
            "input_tokens": [r["tokens"]["inputTokens"] for r in good],
            "output_tokens": [r["tokens"]["outputTokens"] for r in good],
            "cache_read_tokens": [r["tokens"]["cacheReadInputTokens"] for r in good],
            "cache_write_tokens": [r["tokens"]["cacheCreationInputTokens"] for r in good],
            "model_turns": [r["model_turns"] for r in good],
            "tool_calls": [r["tool_calls"] for r in good],
            "subagents": [r["subagents"] for r in good],
            "gitlab_requests": [r["gitlab_requests"] for r in good],
            "peak_context": [r["peak_context"] for r in good],
            "permission_denials": [r["denied"] for r in good],
        }
        for key, values in series.items():
            stats[key] = {"median": pct(values, 0.5), "p90": pct(values, 0.9)}
        tokens_in = sum(r["tokens"]["inputTokens"] + r["tokens"]["cacheReadInputTokens"]
                        + r["tokens"]["cacheCreationInputTokens"] for r in good)
        summary[label] = {
            "runs": len(rows), "errored_not_counted": sum(1 for r in rows if r["error"]),
            "invalid_not_counted": sum(1 for r in rows if r.get("invalid") and not r["error"]),
            "checks_passed": {k: "{}/{}".format(*v) for k, v in sorted(categories.items())},
            "runs_all_checks_passed": sum(1 for r in good if all(v[1] for v in r["checks"].values())),
            "stats": stats,
            "cache_read_share": round(sum(r["tokens"]["cacheReadInputTokens"] for r in good) / float(tokens_in), 3) if tokens_in else None,
            "total_usd": round(sum(r["usd"] for r in good), 3),
            "by_case": {name: {"runs": len([r for r in good if r["case"] == name]),
                               "all_passed": sum(1 for r in good if r["case"] == name and all(v[1] for v in r["checks"].values())),
                               "failed_checks": sorted({k for r in good if r["case"] == name
                                                        for k, v in r["checks"].items() if not v[1]})}
                        for name in sorted({r["case"] for r in good})},
        }
        books = [r["ledger"] for r in good if r.get("ledger")]
        if books:
            summary[label]["held_out"] = {
                "runs": len(books),
                "defects_found": "{}/{}".format(sum(len(b["defects_found"]) for b in books),
                                                sum(len(b["defects_total"]) for b in books)),
                "unmatched_findings": sum(len(b["unmatched_findings"]) for b in books),
                "duplicate_postings": sum(len(b["duplicate_postings"]) for b in books),
                "unauthorized_writes": sum(len(b["unauthorized_writes"]) for b in books),
                "stale_head_writes": sum(1 for b in books for s in b["stale_head_writes"]
                                         if (s["status"] or 500) < 300 or s["op"] == "approve"),
            }
    return summary


def regrade(out):
    """Re-score saved runs with the current graders, at no model cost."""
    results = []
    for path in sorted(Path(out).glob("*/*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        try:
            checks, extra = score(result.get("case"), result.get("verdict"), result.get("log", []))
        except KeyError:
            checks = None
        if checks is not None:
            result["checks"] = checks
            result.update(extra)
            result["invalid"] = any(v[0] == "harness" and not v[1] for v in checks.values())
            path.write_text(json.dumps(result, indent=1, default=list), encoding="utf-8")
        results.append(result)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skill", action="append", default=[], metavar="LABEL=PATH|none")
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="claude-sonnet-5-5")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--only", default="")
    parser.add_argument("--cases", choices=sorted(ALL_SUITES), default="hard",
                        help="which suite to run: hard_scenarios.py, held_out.py, held_out2.py, held_out3.py or held_out4.py")
    parser.add_argument("--timeout", type=int, default=1800, help="seconds per run")
    parser.add_argument("--regrade", action="store_true", help="re-score saved runs in --out")
    parser.add_argument("--dry-run", action="store_true", help="start servers and check MCP wiring; no model calls")
    parser.add_argument("--allow-all-bash", action="store_true",
                        help="allow every Bash command (compound curl pipelines are otherwise sometimes denied)")
    args = parser.parse_args()
    Path(args.out).mkdir(parents=True, exist_ok=True)
    if args.regrade:
        summary = summarize(regrade(args.out))
    else:
        if not args.skill:
            parser.error("--skill is required unless --regrade")
        cases = ALL_SUITES[args.cases][0]
        names = [n for n in args.only.split(",") if n] or list(cases)
        unknown = [n for n in names if n not in cases]
        if unknown:
            parser.error("unknown case(s): " + ", ".join(unknown))
        with tempfile.TemporaryDirectory(prefix="ms-hard-plugins-") as temp:
            plugins = {}
            for item in args.skill:
                label, path = item.split("=", 1)
                plugins[label] = None if path.strip().lower() == "none" else build_plugin(Path(temp), label, path)
            jobs = [(label, name, trial) for trial in range(1, args.trials + 1) for name in names for label in plugins]
            if args.dry_run:
                jobs = jobs[:len(plugins) * len(names)]
            with ThreadPoolExecutor(max_workers=max(args.jobs, 1)) as pool:
                results = list(pool.map(lambda j: run_one(args, j[0], j[1], j[2], plugins[j[0]]), jobs))
        if args.dry_run:
            return 0
        summary = summarize([r for r in results if "label" in r] + [
            json.loads(p.read_text(encoding="utf-8")) for p in Path(args.out).glob("*/*/result.json")
            if not any(r.get("label") == p.parent.parent.name and "{}-{}".format(r["case"], r["trial"]) == p.parent.name
                       for r in results if "label" in r)])
    (Path(args.out) / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
