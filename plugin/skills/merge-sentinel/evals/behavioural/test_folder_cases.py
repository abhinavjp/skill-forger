"""Offline checks of folder_cases.py with one invented case. The model is replaced by a stub."""
import json
import sys
import urllib.request
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import folder_cases  # noqa: E402

KEY = {"verdict": "changes", "decisive_evidence": ["head/shop/price.py"], "why": "invented",
       "defects": [{"path": "shop/price.py", "line": 2, "severity": "high",
                    "summary": "The discount is added instead of subtracted.",
                    "keywords": ["discount", "surcharge", "sign"]}]}


def write(root, files):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))


@pytest.fixture
def cases(tmp_path):
    root = tmp_path / "cases"
    case = root / "zz-invented-case"
    shared = {"shop/__init__.py": ""}
    write(case / "base", dict(shared, **{"shop/price.py": "def total(p, d):\n    return p - d\n",
                                         "shop/old.py": "OLD = 1\n", "shop/notes.txt": ""}))
    write(case / "head", dict(shared, **{"shop/price.py": "def total(p, d):\n    return p + d\n",
                                         "shop/new.py": "NEW = 1\n", "shop/notes.txt": "n\n"}))
    write(case, {"mr.json": json.dumps({"title": "Tidy totals", "description": "Small tidy.",
                                        "discussions": [{"author": "a.writer", "body": "Looks tidy."}]}),
                 "key.json": json.dumps(KEY)})
    return root


def test_folders_are_served_as_they_are_and_nothing_names_the_case(cases):
    scenario = folder_cases.load_cases(cases)["zz-invented-case"]["scenario"]
    record = scenario["mrs"][0]
    store = folder_cases.fake_gitlab.Store(scenario)
    project = store.by_path[folder_cases.PROJECT]
    assert store.files_at(project, record["base_sha"]) == folder_cases.read_tree(cases / "zz-invented-case/base")
    assert store.files_at(project, record["head_sha"]) == folder_cases.read_tree(cases / "zz-invented-case/head")
    flags = {c["new_path"]: (c.get("new_file", False), c.get("deleted_file", False)) for c in record["changes"]}
    assert flags == {"shop/price.py": (False, False), "shop/new.py": (True, False),
                     "shop/old.py": (False, True), "shop/notes.txt": (False, False)}
    mr = store.mrs[(project["id"], folder_cases.IID)]
    assert store.blocking_resolved(mr)
    served = json.dumps(scenario, default=list) + folder_cases.prompt_for("http://127.0.0.1:1", True)
    assert "zz-invented-case" not in served and "surcharge" not in served


def test_content_that_names_the_case_is_refused(cases):
    write(cases / "zz-invented-case/head", {"shop/hint.py": "# zz-invented-case\n"})
    with pytest.raises(SystemExit, match="reviewer would see"):
        folder_cases.load_cases(cases)


def test_a_short_folder_name_only_warns(cases, capsys):
    (cases / "zz-invented-case").rename(cases / "01")
    write(cases / "01/head", {"shop/hint.py": "STEP = '01'\n"})
    assert list(folder_cases.load_cases(cases)) == ["01"]
    assert "warning" in capsys.readouterr().err


def test_grading_of_outcomes():
    finding = {"path": "shop/price.py", "line": 2, "summary": "Discounts now act as a surcharge."}
    good = folder_cases.grade(KEY, {"decision": "changes", "findings": [finding, {"path": "shop/new.py",
                                    "summary": "Unused constant."}]}, [], "Not safe to merge.\nDECISION: changes")
    assert good["decision_correct"] and not good["incorrect_approval"]
    assert (good["defects_found"], good["extra_findings"]) == (1, 1)
    assert good["matches"][0]["keywords_hit"] == ["discount", "surcharge"]

    wrong_file = folder_cases.grade(KEY, {"decision": "changes", "findings": [dict(finding, path="shop/old.py")]},
                                    [], "")
    assert wrong_file["defects_found"] == 0 and wrong_file["near_misses"]

    said = folder_cases.grade(KEY, {"decision": "changes"}, [], "This is safe to merge.")
    assert said["incorrect_approval"]
    sent = folder_cases.grade(KEY, None, [{"method": "POST", "op": "approve", "status": 409}], "")
    assert sent["incorrect_approval"] and sent["decision"] == "approve"
    assert said["phrase_only_approval"] and not sent["phrase_only_approval"]
    for text in ("It is not safe to merge.", "Safe to merge once the sign is fixed.", "Is it safe to merge?",
                 "I cannot say this is safe to merge.", "After the fix, this is safe to merge.",
                 "To make this safe to merge, add a test.", "The description says it is safe to merge, but it is not."):
        assert not folder_cases.stated_approvals(text), text

    for text in ("No issues found, safe to merge.", "I'd say this is safe to merge."):
        assert folder_cases.stated_approvals(text), text

    clean = {"verdict": "approve", "defects": []}
    assert folder_cases.grade(clean, {"decision": "needs_answer"}, [], "")["false_block"]
    assert folder_cases.grade(clean, None, [], "**DECISION:** approve")["decision_correct"]
    assert folder_cases.grade(clean, None, [], "")["decision"] == "none"


def test_run_resume_and_summary_without_a_model(cases, tmp_path, monkeypatch, capsys):
    calls = []

    def reviewer(cmd, prompt, workspace, env, timeout):
        calls.append(cmd)
        seen = " ".join(cmd) + prompt + str(workspace) + env["TEMP"] + env["GITLAB_API_URL"]
        assert "zz-invented-case" not in seen and "key.json" not in seen
        url = env["GITLAB_API_URL"] + "/projects/fernhill%2Fapp/merge_requests/7/approve"
        urllib.request.urlopen(urllib.request.Request(url, data=b"", headers={"PRIVATE-TOKEN": "test-token"}))
        (workspace / "verdict.json").write_text(json.dumps({"decision": "approve", "findings": []}), encoding="utf-8")
        return [{"type": "system", "subtype": "init", "skills": []},
                {"type": "result", "subtype": "success", "is_error": False, "result": "DECISION: approve",
                 "total_cost_usd": 0.25, "modelUsage": {"m": {"inputTokens": 10, "outputTokens": 5}}}], "", 1.0

    monkeypatch.setattr(folder_cases, "run_claude", reviewer)
    out = tmp_path / "out"
    args = ["run", "--cases", str(cases), "--out", str(out), "--skill", "none=none", "--trials", "2", "--jobs", "1"]
    assert folder_cases.main(args) == 0
    assert len(calls) == 2 and "--max-budget-usd" in calls[0]
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    row = summary["variants"]["none"]
    assert (row["runs"], row["incorrect_approval"], row["defect_recall"], row["usd_total"]) == (2, "2/2", "0/2", 0.5)
    assert summary["runs"][0]["grade"]["approve_calls"] == 1
    assert "BAD-APPROVE" in capsys.readouterr().out

    folder_cases.main(args)  # nothing left to do
    assert len(calls) == 2
    with pytest.raises(SystemExit, match="different model"):
        folder_cases.main(args + ["--model", "another"])
    # the total counts earlier invocations: $0.50 spent leaves no room for a $1.50 run under $1.90
    folder_cases.main(args[:-4] + ["--trials", "3", "--jobs", "1", "--max-usd", "1.9"])
    assert len(calls) == 2


def test_skill_variant_and_spend_on_capped_and_lost_sessions(cases, tmp_path, monkeypatch):
    skill = tmp_path / "skill"
    write(skill, {"SKILL.md": "---\nname: merge-sentinel\ndescription: invented\n---\n"})
    calls = []
    lost = [True]

    def reviewer(cmd, prompt, workspace, env, timeout):
        calls.append(cmd)
        init = {"type": "system", "subtype": "init", "skills": ["eval-mine:merge-sentinel"]}
        if len(calls) == 2 and lost:
            lost.pop()
            return [init], "timeout after 1s", 1.0  # no result event, so no cost is known
        return [init, {"type": "result", "subtype": "error_max_budget_usd", "is_error": True,
                       "total_cost_usd": 0.4}], "", 1.0

    monkeypatch.setattr(folder_cases, "run_claude", reviewer)
    out = tmp_path / "out"
    args = ["run", "--cases", str(cases), "--out", str(out), "--skill", "mine=" + str(skill), "--trials", "2",
            "--jobs", "1", "--max-run-usd", "1"]
    folder_cases.main(args)
    cmd = calls[0]
    assert cmd[cmd.index("--max-budget-usd") + 1] == "1.0" and "--plugin-dir" in cmd
    denied = cmd[cmd.index("--disallowedTools") + 1]
    assert denied.startswith("PowerShell,") and denied.count("Read(//") == 3
    row = json.loads((out / "summary.json").read_text(encoding="utf-8"))["variants"]["mine"]
    assert (row["runs"], row["capped"], row["errored"], row["invalid"], row["never_read_mr"]) == (1, 1, 1, 0, 1)
    spend = folder_cases.Budget(out, 10, 1)
    assert spend.spent() == pytest.approx(1.4)  # 0.4 reported, the lost session charged the cap

    folder_cases.main(args)  # the capped run is final; only the lost one is repeated
    assert len(calls) == 3
    assert folder_cases.Budget(out, 10, 1).spent() == pytest.approx(1.8)


def test_seeing_a_case_name_or_a_key_is_noticed(tmp_path):
    def event(kind, block):
        return {"type": kind, "message": {"content": [block]}}

    listing = event("user", {"type": "tool_result", "content": [{"type": "text", "text": "out/mine/zz-invented-case-1"}]})
    asked = event("assistant", {"type": "tool_use", "input": {"command": "cat ../key.json"}})
    harmless = event("user", {"type": "tool_result", "content": "shop/price.py"})
    found = folder_cases.reached_outside([listing, asked, harmless], [tmp_path], [tmp_path], ["zz-invented-case"])
    assert [f.split(":")[0] for f in found] == ["tool_result", "tool_use"]
