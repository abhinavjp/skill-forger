#!/usr/bin/env python3
"""Run the repository checks on this machine. There is no hosted CI.

Usage, from anywhere:

    python packaging/run_local_checks.py
    uv run --no-project --python 3.8 packaging/run_local_checks.py

Every check runs on the interpreter that runs this script, so run it on
Python 3.8 as well before merging. Exits 1 if any check fails.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLAN_EVALS = "plugin/skills/forge-plan/evals"
MERGE_EVALS = "plugin/skills/merge-sentinel/evals"
VALIDATE_EVALS = "plugin/skills/skill-engineer/scripts/validate_evals.py"


def run(command):
    """Run one command from the repository root and capture its output."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    return subprocess.run(
        command,
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
    )


def compile_sources():
    """Syntax-check the files this interpreter must be able to import."""
    errors = []
    paths = sorted(REPO_ROOT.glob("packaging/*.py"))
    paths += sorted(REPO_ROOT.glob(PLAN_EVALS + "/*.py"))
    paths += sorted(REPO_ROOT.glob(MERGE_EVALS + "/**/*.py"))
    paths += sorted(REPO_ROOT.glob("plugin/skills/merge-sentinel/scripts/**/*.py"))
    for path in paths:
        try:
            compile(path.read_bytes(), str(path), "exec")
        except (SyntaxError, ValueError) as error:
            errors.append("{}: {}".format(path, error))
    if not paths:
        errors.append("no Python files found")
    return not errors, "\n".join(errors)


def passes(*arguments):
    def check():
        done = run([sys.executable] + list(arguments))
        return done.returncode == 0, done.stdout

    return check


def strict_run_reports_unmeasured():
    """Without a trusted runner, --strict must fail and say UNMEASURED."""
    done = run(
        [
            sys.executable,
            PLAN_EVALS + "/run_behavioral_evals.py",
            "--strict",
            "--json",
        ]
    )
    try:
        status = json.loads(done.stdout).get("status")
    except ValueError:
        status = None
    return done.returncode == 1 and status == "UNMEASURED", done.stdout


def whitespace():
    """Check committed and uncommitted changes since the branch left main."""
    for main_ref in ("origin/main", "main"):
        base = run(["git", "merge-base", "HEAD", main_ref])
        if base.returncode == 0:
            done = run(["git", "diff", "--check", base.stdout.strip()])
            return done.returncode == 0, done.stdout
    return False, "no origin/main or main to compare with"


def checks():
    found = [
        ("compile packaged Python", compile_sources),
        ("package tests", passes("packaging/test_validate_plugin.py", "-q")),
        ("package validator", passes("packaging/validate_plugin.py")),
        ("forge lint", passes("packaging/forge_lint.py")),
        ("forge lint tests", passes("packaging/test_forge_lint.py", "-q")),
        (
            "forge-plan static evals",
            passes(PLAN_EVALS + "/run_static_evals.py", "--json"),
        ),
        (
            "forge-plan behavioural boundary",
            passes(PLAN_EVALS + "/run_behavioral_evals.py", "--json"),
        ),
        ("strict run without a runner", strict_run_reports_unmeasured),
        (
            "shared Forge static evals",
            passes("plugin/shared/forge/evals/run_static_evals.py", "--json"),
        ),
        (
            "shared eval unit tests",
            passes("-m", "unittest", "plugin.shared.forge.tests.test_run_static_evals"),
        ),
        (
            "merge-sentinel tests",
            passes("-m", "unittest", "discover", "-s", MERGE_EVALS),
        ),
        (
            "merge-sentinel harness tests",
            passes("-m", "unittest", "discover", "-s", MERGE_EVALS + "/behavioural"),
        ),
        (
            "merge-sentinel corpus",
            passes(MERGE_EVALS + "/validate_corpus.py", MERGE_EVALS, "--json"),
        ),
    ]
    for path in sorted(REPO_ROOT.glob("plugin/skills/forge-*/evals/*.json")):
        name = path.relative_to(REPO_ROOT).as_posix()
        found.append(("eval schema " + name, passes(VALIDATE_EVALS, name)))
    found.append(("whitespace since main", whitespace))
    return found


def main():
    version = "{}.{}.{}".format(*sys.version_info[:3])
    print("Python " + version)
    failed = 0
    all_checks = checks()
    for name, check in all_checks:
        ok, output = check()
        print("{}  {}".format("PASS" if ok else "FAIL", name), flush=True)
        if not ok:
            failed += 1
            print("\n".join(output.splitlines()[-25:]))
    print("{} checks, {} failed".format(len(all_checks), failed))
    if sys.version_info[:2] != (3, 8):
        print(
            "Python 3.8 not exercised. Run: "
            "uv run --no-project --python 3.8 packaging/run_local_checks.py"
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
