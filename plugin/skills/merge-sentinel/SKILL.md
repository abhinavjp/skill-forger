---
name: merge-sentinel
description: Review merge requests and local diffs for code defects, regressions, security risks, unsafe scope, and implementation completeness. Use for initial reviews, read-only safety audits, issue-to-code verification, re-reviews after fixes, or validation of resolved review threads. Do not use to implement feedback, fix CI, summarize changes, explain code, or create review skills.
---

# Merge Sentinel

Every review is adversarial by default: try to falsify the change, then keep only what the evidence proves; do not invent findings. Spend no effort that cannot change the answer.

## Evidence: one command

`<skill>` is this folder. Name every merge request in one call. `take` makes a new folder and prints it: `<dir>` below.

```text
python <skill>/scripts/snapshot.py take --mr group/app!12 --mr group/lib!7   # --token-env NAME, --host H or --glab
python <skill>/scripts/snapshot.py take --local --base main
```

It prints state, files, every discussion, every reviewable diff, where changed names are used elsewhere, and failed job logs, so do not fetch these again. Check those uses against the change. Output is paged: never cut it with `head`; request all unread pages together.

Then ask only what is still open, several items per command: `file <dir> <path>...` and `search <dir> <text>...` (both take `--ref base|TAG` and `--project other/repo`), `grep <dir> <text>...` (diffs and discussions only, not the repository), `find <dir> <name>` (another project, such as a dependency's repository). Run each command alone, as written: no shell variables, `cd`, `;`, pipes or heredocs. For a local diff of a few files, read it with git instead. No script, or not GitLab: `references/evidence.md`.

## Judge

- A defect is changed lines causing a concrete failure you traced in code you read. An untraced suspicion is a question, not a defect.
- If the answer to an open question decides whether the changed code is right, the code verdict is `approve with mandatory changes` at best and you do not approve the merge request: raise it as a `Question` finding that says what happens in each case. Answering it is the mandatory change. Search the repository for the answer before you ask. Code that breaks a requirement you can read is a defect, not a question, even when the fix needs a fact you do not have.
- Check a claim the verdict depends on ("fixed", "handled by the library", "tested") at the revision that will actually run, such as the pinned dependency version.
- Before proposing a fix, check who else uses what it changes.
- Keep four results apart: **code verdict** (`approve`, `approve with mandatory changes`, `do not approve`) about the changed code only; **merge eligibility** and **delivery eligibility** (`eligible`, `held`, `unknown`), where conflicts, approvals, pipeline, merge order and release conditions belong; **advisory**, which never holds. Every hold states its basis (a fact or rule you read, never your own preference), its scope, and what clears it.
- Every changed file is `reviewed`, `excluded-with-reason` or `blocked`. No clean verdict while one is blocked or the file count differs from the provider's.

Report the results first, then each finding, holds, file coverage and the reviewed head. Say `safe to merge` only when the code verdict is clean, coverage complete and merge eligibility `eligible`. A merge-order dependency holds the merge request that must wait, not the one that goes first. In a group under one issue, a held merge request holds the group's delivery. A later round supersedes an earlier summary.

## Write for the developer

Every finding, in chat and in the merge request:

**High: Short title** (Blocker, Critical, High, Medium, Low or Question)
**Issue:** what is wrong, with `path:line`.
**Why:** first, in one plain sentence, what a user or the business sees; then when it happens.
**Fix:** what to change.

One problem per finding. Use plain English for a reader whose first language is not English: short sentences, common words, exact names from the code, one example value when it helps. Cut background the reader does not need; keep the condition that triggers the problem. Check that the fix works here before you write it. If it depends on a fact you do not have, say the result needed and ask for the fact. Summaries, re-reviews and developer messages use the same plain style; chat or Teams messages keep the format and language set by the user or project policy.

## Write only what was granted

Without permission, the review is read-only. When the script read the merge request, write and approve only with `publish.py`: connector writes skip its head, duplicate and authority checks. A grant covers the repository, merge requests, operations and conditions the user named; it stays in force on follow-ups and never extends. Publish after all findings are collected: write one file with your file tool and run one command:

```text
python <skill>/scripts/publish.py --input round.json
```

```json
{"rounds": [{"snapshot": "<dir>",
  "grant": {"operations": ["inline-discussion", "top-level-note"], "source": "<the user's words>"},
  "code_verdict": "approve with mandatory changes",
  "operations": [
    {"kind": "inline-discussion", "path": "<changed file>", "line": 40, "severity": "High",
     "title": "...", "issue": "...", "why": "...", "fix": "..."},
    {"kind": "top-level-note", "summary": {"merge": "held", "delivery": "eligible",
     "holds": [{"title": "...", "why": "...", "clear": "..."}], "unread": [], "notes": []}}]}]}
```

The script renders the finding shape and the summary (verdict, findings, holds) and signs them. A reply on a thread that is still not fixed takes the same `severity` to `fix` fields.

Also `reply` (`"thread": "T3", "body": "..."`), `resolve`, `reopen` (a resolved thread whose defect is still there: reopen it, then reply) and `approve` (only if the user named approval). A thread blocks merging: open one only for a defect in that merge request, or a decision or check that must hold it, with the failure, fix and how to verify. Pipeline, approval, publish and merge-order holds go in the note. It checks the live head, places lines, skips what is already raised and reports each outcome.

## Only when needed

`references/review-patterns.md` (subtle contract or concurrency change), `references/risk-overlays.md` (auth, tenancy, money, data, migration), `references/implementation-compliance.md` (an issue or specification is in scope), `references/project-policy.md` (the index says a policy exists), `references/rereview.md` (checking earlier findings), `references/publication.md` (a write failed or must go through a connector).
