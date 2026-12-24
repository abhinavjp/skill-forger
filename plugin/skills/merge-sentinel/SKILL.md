---
name: merge-sentinel
description: Review merge requests and local diffs for code defects, regressions, security risks, unsafe scope, and implementation completeness. Use for initial reviews, read-only safety audits, issue-to-code verification, re-reviews after fixes, or validation of resolved review threads. Do not use to implement feedback, fix CI, summarize changes, explain code, or create review skills.
---

# Merge Sentinel

Every review is adversarial by default: try to falsify the change, then keep only what the evidence proves; do not invent findings.

## Evidence: one command

`<skill>` is this folder. Name every merge request in one call. `take` prints its new folder: `<dir>` below.

```text
python <skill>/scripts/snapshot.py take --mr group/app!12 --mr group/lib!7   # --token-env NAME, --host H or --glab
python <skill>/scripts/snapshot.py take --local --base main   # --policy PATH for review rules the user names
```

It prints state, files, discussions, reviewable diffs, where changed names are used elsewhere, and failed job logs, so do not fetch these. Output is paged: never cut it with `head`; request all unread pages together.

Then ask only what is still open: `file <dir> <path>...` and `search <dir> <text>...` (both take `--ref base|TAG` and `--project other/repo`), `grep <dir> <text>...` (diffs and discussions only), `find <dir> <name>` (another project). Run each command alone, as written: no shell variables, `cd`, `;`, pipes or heredocs. No script, or not GitLab: `references/evidence.md`.

## Find: independent passes

Before applying the rules below, start fresh subagents with this host's own subagent tool, never a model CLI. Give them the target (`<dir>`, head, where the code is), the full `file` and `search` commands, the requirements and the named sections of `references/review-brief.md`, nothing else from this skill:

1. Two independent discovery passes in parallel: Discovery only.
2. One adjudication pass: all three sections and the path of one file with both sets of findings.

Do one pass only for a trivial, low-risk change or a host without a subagent tool. Say which was done.

Turn the adjudicated findings into items (the brief maps `blocks_merge`): confirmed is a `defect`; unconfirmed that would be High or above if true is a `question` with `decides: true`, never only a note; other unconfirmed ones have `decides: false` and `not_blocking_because`. List pre-existing and unverifiable ones separately.

## Judge

- A defect is a concrete failure the change causes or was meant to stop, traced in code you read (a broken requirement you can read is one, even when the fix needs a fact you do not have). An untraced suspicion is a question.
- One failure often has more than one place. Search the other writers, callers and same-pattern sites, changed or not, and name every failing one in that finding. For a fix, also search untouched files for the construct it replaced. For a secret, trace every sender, libraries included.
- High or above names who reaches the bad state (caller, writer or setting) with `path:line`; if you found none, it is a question with `decides: true`.
- Check a claim the result depends on ("fixed", "tested") at the revision that will run, such as the pinned dependency version.
- Every changed file is `reviewed`, `excluded-with-reason` or `blocked`; list the blocked ones in `unread`.

## The result: one command, every review

Write every item into one file, then run `python <skill>/scripts/verdict.py --input review.json`. One round per merge request; rounds in one file are one delivery group. To publish, run `publish.py` (below) instead: it prints the same result first.

```json
{"rounds": [{"snapshot": "<dir>", "head": "<its head>", "unread": [], "relies_on": [
    {"fact": "<what the change needs to be true>", "at": "<path>:12", "quote": "<words copied from there>"}], "items": [
  {"type": "defect", "severity": "High", "path": "<changed file>", "line": 40, "title": "...", "issue": "...", "why": "...", "fix": "..."},
  {"type": "question", "decides": true, "search": ["<terms you searched>"], "title": "...", "issue": "...", "why": "...", "fix": "<the answer needed>"},
  {"type": "dependency", "mr": "group/lib!7", "why": "<the fact that sets the order>"},
  {"type": "gate", "scope": "delivery", "title": "...", "basis": "<the rule or fact you read>", "clear": "..."},
  {"type": "advisory", "title": "...", "not_blocking_because": "..."}]}]}
```

`relies_on` lists every value, unit, rule or behaviour of other code that this change needs and its own lines do not show: quote where it is settled (`base:<path>:12` for the old version), or mark it `{"fact": "...", "status": "open", "item": 1}` when nothing you can read settles it, and raise it as a blocking defect, a deciding question or a dependency, never a gate. `decides` is true when the answer decides whether the changed code is right. A `dependency` goes in the round of the merge request that waits. A `gate` needs a written rule that requires it (policy, issue, description or user). The script computes the verdict, merge and delivery eligibility, holds and approval. If it lists problems, fix them and rerun. Any defect means changes are required. Only a Medium or Low one that can wait may say `"blocks": false` with `"not_blocking_because"`; with nothing else open, the verdict is "no blockers, follow-ups open", never an approval. Report its block as written, then each finding, file coverage and the reviewed head. A later round supersedes an earlier summary. Answer each gate the index lists in its round, not as a `gate` item: `"gates": {"<id>": {"state": "met|unmet|unknown", "basis": "<fact or quote>"}}`; met without a basis is `unknown`.

## Write for the developer

Every finding, in chat and in the merge request:

**High: Short title** (Blocker, Critical, High, Medium, Low or Question)
**Issue:** what is wrong, with `path:line`.
**Why:** first, in one plain sentence, what a user or the business sees; then when it happens.
**Fix:** what to change.

One problem per finding. Use plain English for a reader whose first language is not English: short sentences, common words, exact names from the code. Keep the condition that triggers the problem. Check that the fix works here and breaks no other user of what it changes. If it depends on a fact you do not have, say the result needed and ask for the fact. Summaries and messages use the same style, in the format and language the user or project policy sets.

## Write only what was granted

Without permission, the review is read-only. If the script read the merge request, write and approve only with `publish.py`, never a connector. A grant covers only the repository, merge requests, operations and conditions the user named, and stays in force on follow-ups. Publish after all findings are collected: add to the same file, per round, `"grant": {"operations": [...], "source": "<the user's words>"}` and `"operations"`, then run `python <skill>/scripts/publish.py --input review.json`.

Operations: `{"kind": "inline-discussion", "item": 1}` (a defect or question), `{"kind": "top-level-note", "summary": true}` (rendered from the result; may be `{"fixed": [...], "notes": [...]}`), `reply` (`"thread": "T3"` with `"body"`, or `"item"` for a finding still not fixed), `resolve` (with `"reason"`, `"at"` and `"quote"`: see `references/rereview.md`), `reopen` (resolved, but the defect remains; then reply) and `approve` (only if the user named approval; if it is refused, the rest is still sent).

## Only when needed

`references/review-patterns.md` (subtle contract or concurrency change), `references/risk-overlays.md` (auth, tenancy, money, data, migration), `references/implementation-compliance.md` (an issue or specification is in scope), `references/project-policy.md` (the index or the user names a policy), `references/rereview.md` (checking earlier findings), `references/publication.md` (a write failed or must go through a connector).
