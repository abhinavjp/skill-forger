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
python <skill>/scripts/snapshot.py take --local --base main   # --policy PATH for review rules the user names
```

It prints state, files, every discussion, every reviewable diff, where changed names are used elsewhere, and failed job logs, so do not fetch these again. Check those uses against the change. Output is paged: never cut it with `head`; request all unread pages together.

Then ask only what is still open, several items per command: `file <dir> <path>...` and `search <dir> <text>...` (both take `--ref base|TAG` and `--project other/repo`), `grep <dir> <text>...` (diffs and discussions only, not the repository), `find <dir> <name>` (another project, such as a dependency's repository). Run each command alone, as written: no shell variables, `cd`, `;`, pipes or heredocs. No script, or not GitLab: `references/evidence.md`.

## Judge

- A defect is a concrete failure the change causes or was meant to stop, traced in code you read, including code that breaks a requirement you can read: that is a defect, not a question, even when the fix needs a fact you do not have. An untraced suspicion is a question.
- One failure often has more than one place. Search the other writers, callers and same-pattern sites of what the change guards or alters, changed or not, and name every failing one in that finding. For a fix, also search files it did not touch for the construct it replaced, such as sibling implementations. For a secret, trace every sender, including a library's own client.
- Check new calls' default output, page and length limits against real data sizes, not test data.
- High or above names who reaches the bad state (caller, writer, entry point or setting) with `path:line`. If you found none, ask a question with `decides: true` instead.
- Check a claim the result depends on ("fixed", "handled by the library", "tested") at the revision that will actually run, such as the pinned dependency version.
- Before proposing a fix, check who else uses what it changes.
- Every changed file is `reviewed`, `excluded-with-reason` or `blocked`; list the blocked ones in `unread`.

## The result: one more command, every review

Write every raised item into one file with your file tool, then run `python <skill>/scripts/verdict.py --input review.json`. One round per merge request; rounds in one file are one delivery group. Use `[]` for no items. When you will publish, run `publish.py` (below) instead: it prints the same result first.

```json
{"rounds": [{"snapshot": "<dir>", "head": "<its head>", "unread": [], "relies_on": [
    {"fact": "<what the change needs to be true>", "at": "<path>:12", "quote": "<words copied from there>"}], "items": [
  {"type": "defect", "severity": "High", "path": "<changed file>", "line": 40, "title": "...", "issue": "...", "why": "...", "fix": "..."},
  {"type": "question", "decides": true, "search": ["<terms you searched>"], "title": "...", "issue": "...", "why": "...", "fix": "<the answer needed>"},
  {"type": "dependency", "mr": "group/lib!7", "why": "<the fact that sets the order>"},
  {"type": "gate", "scope": "delivery", "title": "...", "basis": "<the rule or fact you read>", "clear": "..."},
  {"type": "advisory", "title": "...", "not_blocking_because": "..."}]}]}
```

`relies_on` lists every value, unit, rule or behaviour of other code that this change is only right if, and that its own lines do not show: quote where it is settled (`base:<path>:12` for the old version), or mark it `{"fact": "...", "status": "open", "item": 1}` when nothing you can read settles it (a plausible choice is not settled), and raise it as a defect or a deciding question, never a gate. `decides` is true when the answer decides whether the changed code is right. A `dependency` goes in the round of the merge request that waits. A `gate` needs a written rule that requires it (policy, issue, description or user); good practice you would prefer is an advisory. The script computes the code verdict, merge and delivery eligibility, holds and whether approval is allowed, from the items and the provider's state. If it lists problems, fix them and run it again. Report its block as written, then each finding, file coverage and the reviewed head. A later round supersedes an earlier summary. Answer each gate the index lists, in its round and not as a `gate` item: `"gates": {"<id>": {"state": "met", "basis": "<fact or quote>"}}` (`met`, `unmet` or `unknown`; unanswered, or met without a basis, is `unknown`).

## Write for the developer

Every finding, in chat and in the merge request:

**High: Short title** (Blocker, Critical, High, Medium, Low or Question)
**Issue:** what is wrong, with `path:line`.
**Why:** first, in one plain sentence, what a user or the business sees; then when it happens.
**Fix:** what to change.

One problem per finding. Use plain English for a reader whose first language is not English: short sentences, common words, exact names from the code, one example value when it helps. Cut background the reader does not need; keep the condition that triggers the problem. Check that the fix works here before you write it. If it depends on a fact you do not have, say the result needed and ask for the fact. Summaries, re-reviews and developer messages use the same plain style; chat or Teams messages keep the format and language set by the user or project policy.

## Write only what was granted

Without permission, the review is read-only. When the script read the merge request, write and approve only with `publish.py`: connector writes skip its head, duplicate and authority checks. A grant covers the repository, merge requests, operations and conditions the user named; it stays in force on follow-ups and never extends. Publish after all findings are collected: add to the same file, per round, `"grant": {"operations": [...], "source": "<the user's words>"}` and `"operations"`, then run `python <skill>/scripts/publish.py --input review.json`.

Operations: `{"kind": "inline-discussion", "item": 1}` (a defect or question), `{"kind": "top-level-note", "summary": true}` (rendered from the result; may be `{"fixed": [...], "notes": [...]}`), `reply` (`"thread": "T3"` with `"body"`, or `"item"` for a finding still not fixed), `resolve` (with `"reason"`, plus `"at"` and `"quote"`: words at the reviewed head that show the failure can no longer happen; a question thread may quote the answering reply at `T3`; neither if its file is gone), `reopen` (resolved, but the defect remains; then reply) and `approve` (only if the user named approval; if the result, grant or provider refuses it, the rest is still sent and the note says so).

## Only when needed

`references/review-patterns.md` (subtle contract or concurrency change), `references/risk-overlays.md` (auth, tenancy, money, data, migration), `references/implementation-compliance.md` (an issue or specification is in scope), `references/project-policy.md` (the index or the user names a policy), `references/rereview.md` (checking earlier findings), `references/publication.md` (a write failed or must go through a connector).
