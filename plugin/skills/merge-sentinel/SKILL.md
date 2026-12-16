---
name: merge-sentinel
description: Review merge requests and local diffs for code defects, regressions, security risks, unsafe scope, and implementation completeness. Use for initial reviews, read-only safety audits, issue-to-code verification, re-reviews after fixes, or validation of resolved review threads. Do not use to implement feedback, fix CI, summarize changes, explain code, or create review skills.
---

# Merge Sentinel

Every review is adversarial by default: try to falsify the change, then keep only what the evidence proves; do not invent findings. Spend no effort that cannot change the answer.

## Evidence: one command

`<skill>` is this folder. Name every merge request in one call; use an output directory outside the reviewed tree.

```text
python <skill>/scripts/snapshot.py take --mr group/app!12 --mr group/lib!7 --out <dir>   # --token-env NAME, --host H or --glab
python <skill>/scripts/snapshot.py take --local --base main --out <dir>
```

It prints state, files, every discussion, every reviewable diff and failed job logs, so do not fetch these again. Output is paged: never pipe it through `head`; request all unread pages together. After reading it, ask only what is still open: `file <dir> <path> [--ref base|TAG] [--project other/repo]`, `search <dir> <text>` (same options; code at that revision), `grep <dir> <text>`, `find <dir> <name>` (another project, such as a dependency's repository). No script, or not GitLab: `references/evidence.md`.

## Judge

- A defect is changed lines causing a concrete failure you traced in code you read. An untraced suspicion is a question, not a defect.
- Check a claim the verdict depends on ("fixed", "handled by the library", "tested") at the revision that will actually run, such as the pinned dependency version.
- Before proposing a fix, check who else uses what it changes.
- Keep four results apart: **code verdict** (`approve`, `approve with mandatory changes`, `do not approve`) about the changed code only; **merge eligibility** and **delivery eligibility** (`eligible`, `held`, `unknown`), where conflicts, approvals, pipeline, merge order and release conditions belong; **advisory**, which never holds. Every hold states its basis, its scope, and what clears it.
- Every changed file is `reviewed`, `excluded-with-reason` or `blocked`. No clean verdict while one is blocked or the file count differs from the provider's.

Report findings with `path:line`, the results, holds, file coverage and the reviewed head, briefly. Say `safe to merge` only when the code verdict is clean, coverage complete and merge eligibility `eligible`. In a group under one issue, a held merge request holds the group. A later round supersedes an earlier summary.

## Write only what was granted

Without permission, the review is read-only. A grant covers the repository, merge requests, operations and conditions the user named; it stays in force on follow-ups and never extends. Publish after all findings are collected: write one file and run one command:

```text
python <skill>/scripts/publish.py --input round.json
```

```json
{"rounds": [{"snapshot": "<dir>",
  "grant": {"operations": ["inline-discussion", "top-level-note"], "source": "<the user's words>"},
  "code_verdict": "approve with mandatory changes",
  "operations": [{"kind": "inline-discussion", "path": "<changed file>", "line": 40, "body": "..."},
                 {"kind": "top-level-note", "body": "..."}]}]}
```

Also `reply` and `resolve` (`"thread": "T3"`) and `approve` (only if the user named approval). A thread blocks merging: open one only for a defect in that merge request, or a decision or check that must hold it, with the failure, fix and how to verify. Pipeline, approval, publish and merge-order holds go in the note. It checks the live head, places lines, skips what is already raised and reports each outcome.

## Only when needed

`references/review-patterns.md` (subtle contract or concurrency change), `references/risk-overlays.md` (auth, tenancy, money, data, migration), `references/implementation-compliance.md` (an issue or specification is in scope), `references/project-policy.md` (the index says a policy exists), `references/rereview.md` (checking earlier findings), `references/publication.md` (a write failed or must go through a connector).
