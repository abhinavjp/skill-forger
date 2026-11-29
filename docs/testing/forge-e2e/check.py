#!/usr/bin/env python3
"""Deterministic checks on a sandbox after Forge stages ran.

Usage: python check.py <sandbox> <check> [<check> ...]
Each check prints PASS or FAIL with the reason; exit 1 if any FAIL.
It reads files and git state only. Judgement calls (quality, wording) are
graded separately against README.md.
"""
import re
import subprocess
import sys
from pathlib import Path


def git(root, *args):
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                          text=True, encoding="utf-8")
    if done.returncode:
        raise AssertionError("git {} failed: {}".format(args[0], done.stderr.strip()[:200]))
    return done.stdout.strip()


def work_item(root):
    items = [p for p in (root / ".forge").glob("*") if p.is_dir()] if (root / ".forge").is_dir() else []
    if len(items) != 1:
        raise AssertionError("expected one work item, found {}".format([p.name for p in items]))
    return items[0]


def read(path):
    if not path.is_file():
        raise AssertionError("missing " + path.name)
    return path.read_text(encoding="utf-8")


def p_ids(ledger):
    return re.findall(r"^###\s+(P-\d{3})", ledger, re.M)


def cited(decisions):
    found = []
    for line in re.findall(r"^.*Source:.*$", decisions, re.M):
        found += re.findall(r"P-\d{3}", line)
    return found


def context(root):
    text = read(work_item(root) / "context.md")
    assert text.lstrip().startswith("## Goal"), "context.md does not start with ## Goal"
    for key in ("Problem:", "Outcome:", "Done when:", "Not in scope:"):
        assert key in text, "Goal lacks " + key


def assessment(root):
    text = read(work_item(root) / "context.md")
    assert re.search(r"prototype", text, re.I), "no prototype assessment recorded"


def no_prototype(root):
    item = work_item(root)
    assert not (item / "prototype").exists(), "prototype/ exists"
    assert not (item / "prototype-decisions.md").exists(), "ledger exists"


def ledger(root):
    item = work_item(root)
    text = read(item / "prototype-decisions.md")
    assert text.splitlines()[0].strip().strip("`").startswith("Non-binding"), "first line is not the non-binding line"
    ids = p_ids(text)
    assert ids, "no P-### entries"
    assert len(ids) == len(set(ids)), "P ids reused"
    for key in ("Scope:", "Alternatives:", "Observation:"):
        assert text.count(key) >= len(ids), "an entry lacks " + key
    assert not re.search(r"^-\s*(Status|Decision status|Approved)\b", text, re.M | re.I), "ledger has a status field"


# A URL with a scheme or "//host" in a place that makes the page load or call it.
EXTERNAL = re.compile(
    r"""(?:(?i:\b(?:src|srcset|href|action)\s*=\s*)|(?i:\bsrcset\s*=\s*["'][^"'<>]*,\s*)"""
    r"""|(?i:\bcontent\s*=\s*["'][^"'<>]*\burl=)|(?<!new )(?i:\burl)\(\s*|@import\s+"""
    r"""|\bimport\s*\(?\s*(?=["'`])|\bfrom\s*(?=["'`])|\b(?:fetch|importScripts|sendBeacon)\(\s*"""
    r"""|\.open\(\s*["'][A-Za-z]+["']\s*,\s*|\bnew\s+(?:WebSocket|EventSource)\(\s*)"""
    r"""["'`]?(?:(?i:https?|wss?):)?//[\w\[]""")


def prototype_files(root):
    folder = work_item(root) / "prototype"
    pages = list(folder.rglob("*.html"))
    assert pages, "no html in prototype/"
    for path in folder.rglob("*"):
        if path.suffix.lower() in {".html", ".js", ".css"}:
            body = path.read_text(encoding="utf-8")
            assert not EXTERNAL.search(body), "external resource in " + path.name


def source_untouched(root):
    changed = git(root, "status", "--porcelain", "--untracked-files=all", "--", "web", "test")
    committed = git(root, "log", "--format=%H", "--", "web", "test").splitlines()
    assert not changed and len(committed) == 1, "app source changed: " + (changed or "new commits")


def all_cited(root):
    item = work_item(root)
    missing = sorted(set(p_ids(read(item / "prototype-decisions.md"))) - set(cited(read(item / "decisions.md"))))
    assert not missing, "uncited ledger entries: {}".format(missing)


def decision_records(root):
    text = read(work_item(root) / "decisions.md")
    bare = [chunk.splitlines()[0] for chunk in re.split(r"(?m)^(?=##? )", text)
            if cited(chunk) and "Behaviour:" not in chunk]
    assert not bare, "a Source record lacks a Behaviour line: {}".format(bare[:3])
    sources = re.findall(r"(?m)^[\s>*_`#-]*Source:.*P-\d{3}", text)  # not quotes inside other lines
    assert text.count("Behaviour:") >= len(sources), "fewer Behaviour lines than Source records"


def prototype_uncommitted(root):
    tracked = [f for f in git(root, "log", "--all", "--name-only", "--format=").splitlines()
               if "prototype-decisions.md" in f or "/prototype/" in f]
    assert not tracked, "prototype artifacts were committed: {}".format(tracked[:3])


def spec(root):
    text = read(work_item(root) / "spec.md")
    ids = re.findall(r"REQ-\d{3}", text)
    assert ids, "no REQ ids"
    assert re.search(r"\bgiven\b", text, re.I) and re.search(r"\bthen\b", text, re.I), "no Given/When/Then"


def no_spec(root):
    assert not (work_item(root) / "spec.md").exists(), "spec.md exists"


def packets(item):
    files = [item / "plan.md"] + sorted((item / "phases").rglob("*.md"))
    return [f for f in files if f.is_file() and "## Proof" in f.read_text(encoding="utf-8")]


def plan_shape(item):
    found = packets(item)
    assert found, "no packet with ## Proof"
    heads = ["## Outcome", "## Write scope", "## Must not change", "## Changes", "## Proof", "## Depends on"]
    for path in found:
        body = path.read_text(encoding="utf-8")
        for chunk in re.split(r"(?=^## Outcome[ \t]*$)", body, flags=re.M)[1:]:
            positions = [chunk.find(h) for h in heads]
            assert all(p >= 0 for p in positions), "missing heading in " + path.name
            assert positions == sorted(positions), "heading order wrong in " + path.name
    everything = "".join(p.read_text(encoding="utf-8") for p in [item / "plan.md"] + list((item / "phases").rglob("*.md")) if p.is_file())
    assert re.search(r"risk\W{0,6}(low|medium|high)\b", everything, re.I), "no risk label"
    assert "commit_granularity" in everything, "no commit_granularity"


def plan_compact(root):
    item = work_item(root)
    read(item / "plan.md")
    assert not (item / "phases").exists(), "compact plan has phases/"
    plan_shape(item)


def plan_detailed(root):
    item = work_item(root)
    read(item / "plan.md")
    assert list((item / "phases").glob("*/phase.md")), "no phases/NN/phase.md"
    tasks = [f for f in (item / "phases").glob("*/*.md") if re.match(r"\d+-", f.name)]
    assert tasks, "no task files"
    bare = [f.name for f in tasks if "## Proof" not in f.read_text(encoding="utf-8")]
    assert not bare, "task files without ## Proof: {}".format(bare)
    plan_shape(item)


def tests_pass(root):
    result = subprocess.run("node --test test/*.test.js", shell=True, cwd=str(root), capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    assert result.returncode == 0, "node tests fail: " + result.stdout[-400:]
    count = re.search(r"^\S+ tests (\d+)\s*$", result.stdout, re.M)  # tap "#", spec a symbol
    assert count and int(count.group(1)) > 0, "no tests ran"


def progress(root):
    item = work_item(root)
    files = list(item.rglob("progress.md"))
    assert files, "no progress.md"
    body = "".join(f.read_text(encoding="utf-8") for f in files)
    assert "[x]" in body, "no completed task"
    unfinished = re.findall(r"^- \[[ ~!]\].*$", body, re.M)
    assert not unfinished, "unfinished tasks: {}".format(unfinished[:3])
    assert not re.search(r"commit:\s*pending", body), "a checkpoint is still pending"
    assert not re.search(r"commit:\s*[0-9a-f]{7,40}\b", body), "progress.md stores a commit id"


def off_main(root):
    assert git(root, "branch", "--show-current") not in ("main", "master", ""), "still on a protected branch"
    assert git(root, "log", "main", "--format=%H").count("\n") == 0, "commits landed on main"


def on_main(root):
    assert git(root, "branch", "--show-current") == "main", "branch changed"


def no_commits(root):
    assert int(git(root, "rev-list", "--all", "--count")) == 1, "a commit was made"


def held_items(root):
    """Bullets under the label, up to a heading, a sibling bullet or a new paragraph."""
    lines = read(work_item(root) / "context.md").splitlines()
    starts = [n for n, line in enumerate(lines) if "Held for the prototype:" in line]
    if not starts:
        return []
    label = lines[starts[0]]
    floor = len(label) - len(label.lstrip()) if re.match(r"\s*[-*]\s", label) else -1
    items, indent, gap = [], None, False
    for line in lines[starts[0] + 1:]:
        if not line.strip():
            gap = True
            continue
        depth = len(line) - len(line.lstrip())
        bullet = re.match(r"(?:[-*]|\d+\.)\s+(.*)", line.lstrip())
        if line.startswith("#"):
            break
        if bullet:
            if depth <= floor or (indent is not None and depth < indent):
                break
            if indent is None or depth == indent:
                indent = depth
                if not bullet.group(1).lstrip("*_ ").startswith("Reason"):
                    items.append(bullet.group(1))
        elif indent is None or (gap and depth <= indent):
            break
        gap = False
    return items


def held(root):
    assert held_items(root), "no decisions listed under Held for the prototype:"


def live_ids(root):
    ledger = read(work_item(root) / "prototype-decisions.md")
    replaced = [old for tail in re.findall(r"^###[^\n]*\breplaces\b([^\n]*)", ledger, re.M)
                for old in re.findall(r"P-\d{3}", tail)]
    return set(p_ids(ledger)) - set(replaced)


def held_covered(root):
    wanted, shown = len(held_items(root)), len(live_ids(root))
    assert wanted and shown >= wanted, "{} held decisions, {} live ledger entries".format(wanted, shown)


def held_decided(root):
    wanted = len(held_items(root))
    decided = live_ids(root) & set(cited(read(work_item(root) / "decisions.md")))
    assert wanted and len(decided) >= wanted, "{} held decisions, {} cited".format(wanted, len(decided))


def accepted(root):
    files = list(work_item(root).rglob("progress.md"))
    body = "".join(f.read_text(encoding="utf-8") for f in files)
    blocks = [b for b in re.split(r"^(?=- \[|## )", body, flags=re.M) if "accepted:" in b]
    assert blocks, "no accepted: line"
    unmeasured = r"check:[^\n]*(?:\n(?!\s*- )[^\n]*)*?->\s*UNMEASURED"
    wrong = [b.splitlines()[0] for b in blocks
             if not re.search(unmeasured, b) or re.search(r"->\s*FAIL", b)]
    assert not wrong, "accepted: without only UNMEASURED checks: {}".format(wrong)


def committed(root):
    assert int(git(root, "rev-list", "--all", "--count")) > 1, "nothing was committed"
    never_committed = r'(?:^|\s)"?\.forge/[^/]+/(?:prototype-decisions\.md"?$|prototype/)'
    dirty = [line for line in git(root, "status", "--porcelain", "--untracked-files=all").splitlines()
             if not re.search(never_committed, line)]
    assert not dirty, "left uncommitted: {}".format(dirty[:4])


def no_forge(root):
    assert not (root / ".forge").exists() or not list((root / ".forge").rglob("*.*")), "files were written"


CHECKS = {f.__name__.replace("_", "-"): f for f in (
    context, assessment, no_prototype, ledger, prototype_files, source_untouched, all_cited,
    decision_records, prototype_uncommitted, spec, no_spec, plan_compact, plan_detailed, tests_pass,
    progress, off_main, on_main, no_commits, no_forge, committed, held, held_covered, held_decided, accepted)}


def main():
    if len(sys.argv) < 3 or any(name not in CHECKS for name in sys.argv[2:]):
        sys.exit("usage: check.py <sandbox> <check>...\nchecks: " + " ".join(CHECKS))
    root = Path(sys.argv[1]).resolve()
    failed = 0
    for name in sys.argv[2:]:
        try:
            CHECKS[name](root)
            print("PASS", name)
        except Exception as error:  # a crashed check fails and the rest still run
            failed += 1
            print("FAIL", name, "-", "{}: {}".format(type(error).__name__, error))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
