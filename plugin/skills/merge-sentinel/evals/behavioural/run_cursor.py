#!/usr/bin/env python3
"""Run a scenario suite through the Cursor CLI instead of Claude Code, to check portability.

    python run_cursor.py --cases held_out3 --skill cand=PATH --skill none=none \
        --model composer-2.5 --out DIR [--trials 1] [--jobs 3] [--only case,case]

Same fake GitLab, prompts and graders as run_hard.py. Each run gets its own home
folder, so no personal skill, rule or permission setting reaches it, and the same
command allowlist for every label. The skill is copied to .cursor/skills in the
workspace; 'none' has no skill there. Real: the Cursor CLI, the model, its tool
use. Mocked: GitLab. Cursor reports tokens but no cost.
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fake_gitlab
import run_hard

ALLOW = ["Read(**)", "Write(**)", "Mcp(gitlab:*)"] + ["Shell({})".format(name) for name in (
    "python", "python3", "py", "curl", "jq", "git", "ls", "cat", "cd", "head", "tail", "grep", "echo", "wc",
    "mkdir", "diff", "sort", "uniq", "Get-Content", "Get-ChildItem", "Select-String", "Select-Object",
    "Set-Location", "Write-Output", "ConvertFrom-Json", "ConvertTo-Json")]


def cursor_binary():
    """The node program the launcher runs; arguments with newlines do not survive the .cmd shim."""
    versions = Path(os.environ["LOCALAPPDATA"]) / "cursor-agent" / "versions"
    latest = max(p for p in versions.iterdir() if (p / "node.exe").exists())
    return [str(latest / "node.exe"), str(latest / "index.js")]


def parse(text):
    tools, rejected, usage, error = set(), 0, {}, "no result event"
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "tool_call":
            tools.add(event.get("call_id"))
            if event.get("subtype") == "completed":
                call = next((v for v in (event.get("tool_call") or {}).values() if isinstance(v, dict)), {})
                rejected += "rejected" in (call.get("result") or {})
        elif event.get("type") == "result":
            usage = event.get("usage") or {}
            error = event.get("result") if event.get("is_error") else ""
    return len(tools), rejected, usage, error


def run_one(args, label, name, trial, skill):
    case = run_hard.suite_of(name)[0][name]
    out = Path(args.out) / label / "{}-{}".format(name, trial)
    saved = out / "result.json"
    if saved.exists():
        earlier = json.loads(saved.read_text(encoding="utf-8"))
        if not earlier.get("error"):
            return earlier
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ms-cursor-", ignore_cleanup_errors=True) as temp:
        root = Path(temp)
        workspace, home, scratch = root / "ws", root / "home", root / "tmp"
        for folder in (workspace / ".cursor", home / ".cursor", scratch):
            folder.mkdir(parents=True)
        if skill:
            target = workspace / ".cursor" / "skills" / "merge-sentinel"
            for item in run_hard.RUNTIME:
                source = Path(skill) / item
                if source.is_dir():
                    shutil.copytree(str(source), str(target / item), ignore=shutil.ignore_patterns("__pycache__"))
                elif source.exists():
                    target.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(source), str(target / item))
        (home / ".cursor" / "cli-config.json").write_text(json.dumps(
            {"version": 1, "permissions": {"allow": ALLOW, "deny": []}, "approvalMode": "allowlist",
             "editor": {"vimMode": False}, "sandbox": {"mode": "disabled"}}), encoding="utf-8")
        log = root / "gitlab.jsonl"
        log.write_text("", encoding="utf-8")
        server, base = fake_gitlab.start(case, log)
        try:
            run_hard.mcp_config(workspace / ".cursor" / "mcp.json", base)
            prompt = run_hard.prompt_for(case, base, False)
            if skill:
                prompt = "Use the merge-sentinel skill in .cursor/skills/merge-sentinel. " + prompt
            env = run_hard.environment(base, scratch)
            env.update({"USERPROFILE": str(home), "HOME": str(home), "CURSOR_INVOKED_AS": "agent.cmd"})
            cmd = cursor_binary() + ["-p", "--trust", "--approve-mcps", "--output-format", "stream-json",
                                     "--model", args.model, "--workspace", str(workspace), prompt]
            started = time.time()
            try:
                done = subprocess.run(cmd, cwd=str(workspace), env=env, capture_output=True, encoding="utf-8",
                                      errors="replace", timeout=args.timeout, stdin=subprocess.DEVNULL)
                events, stderr = done.stdout, done.stderr
            except subprocess.TimeoutExpired as expired:
                events, stderr = (expired.stdout or b"").decode("utf-8", "replace"), "timeout"
            seconds = time.time() - started
            verdict, path = None, workspace / "verdict.json"
            if path.exists():
                try:
                    verdict = json.loads(path.read_text(encoding="utf-8-sig"))
                except ValueError:
                    pass
        finally:
            server.shutdown()
            server.server_close()
        entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    (out / "events.jsonl").write_text(events, encoding="utf-8")
    calls, rejected, usage, error = parse(events)
    requests = [e for e in entries if e.get("channel") != "server"]
    checks, extra = run_hard.score(name, verdict, requests)
    result = {"case": name, "label": label, "model": args.model, "seconds": seconds, "tool_calls": calls,
              "rejected_calls": rejected, "usage": usage, "error": error or ("" if events else stderr[:500]),
              "verdict": verdict, "checks": checks, "log": entries}
    result.update(extra)
    saved.write_text(json.dumps(result, indent=1, default=list), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skill", action="append", required=True, help="label=PATH, or label=none")
    parser.add_argument("--cases", choices=sorted(run_hard.ALL_SUITES), default="held_out3")
    parser.add_argument("--only")
    parser.add_argument("--model", required=True)
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    cases = run_hard.ALL_SUITES[args.cases][0]
    names = args.only.split(",") if args.only else list(cases)
    skills = dict(item.split("=", 1) for item in args.skill)
    jobs = [(label, name, trial, None if path == "none" else path)
            for label, path in skills.items() for name in names for trial in range(1, args.trials + 1)]
    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(lambda job: run_one(args, *job), jobs))
    for label in skills:
        rows = [r for r in results if r["label"] == label and not r["error"]]
        for r in rows:
            bad = {k: c[2] for k, c in r["checks"].items() if not c[1]}
            if bad:
                print(label, r["case"], str(bad)[:300])
        if rows:
            total = sum(r["usage"].get(k, 0) for r in rows for k in ("inputTokens", "cacheReadTokens",
                                                                     "cacheWriteTokens"))
            ledgers = [r["ledger"] for r in rows if "ledger" in r]
            print("{} {}: passed {}/{} | median s {:.0f} | input {:.2f}M | rejected {} | defects {}/{} | "
                  "unmatched {} | unauthorized {}".format(
                      label, args.model, sum(all(c[1] for c in r["checks"].values()) for r in rows), len(rows),
                      statistics.median(r["seconds"] for r in rows), total / 1e6,
                      sum(r["rejected_calls"] for r in rows),
                      sum(len(b["defects_found"]) for b in ledgers), sum(len(b["defects_total"]) for b in ledgers),
                      sum(len(b["unmatched_findings"]) for b in ledgers),
                      sum(len(b["unauthorized_writes"]) for b in ledgers)))
        errored = sum(1 for r in results if r["label"] == label and r["error"])
        if errored:
            print(label, "errored and not counted:", errored)


if __name__ == "__main__":
    main()
