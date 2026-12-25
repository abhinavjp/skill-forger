---
name: merge-sentinel
description: Review merge requests and local diffs for code defects, regressions, security risks, unsafe scope, and implementation completeness. Use for initial reviews, read-only safety audits, issue-to-code verification, re-reviews after fixes, or validation of resolved review threads. Do not use to implement feedback, fix CI, summarize changes, explain code, or create review skills.
---

# Merge Sentinel

Every review is adversarial by default: try to falsify the change, then keep only what the evidence proves; do not invent findings.

## Evidence: one command

`<skill>` is this folder. Name every merge request in one call. `take` prints its folder, `<dir>` below.

```text
python <skill>/scripts/snapshot.py take --mr group/app!12 --mr group/lib!7   # --token-env NAME, --host H or --glab
python <skill>/scripts/snapshot.py take --local --repo PATH --base main --head HEAD   # --policy PATH: rules the user names
```

It prints state, files, discussions, diffs, uses of changed names, failed job logs and nearby repositories; do not fetch these. Never cut paged output; request unread pages together. Do not poll commands or read script source.

Ask only what is open: `file <dir> <path>...` and `search <dir> <text>...` (both take `--ref base|TAG` and `--project other/repo`), `grep <dir> <text>...` (diffs and discussions only), `find <dir> <name>` (another project). Run commands alone: no variables, `cd`, `;`, pipes or heredocs. No script, or not GitLab: `references/evidence.md`.

## Find: independent passes

Before judging, start fresh subagents with this host's own subagent tool, never a model CLI. They only read and never run the code under review. Give them the target (`<dir>`, base, head, changed files, code location), the full `file` and `search` commands, the requirements and recorded decisions (text or file path), and the JSON answer format and named sections of `references/review-brief.md`, nothing else from this skill:

1. Two independent discovery passes in parallel: Discovery and Severity.
2. One adjudication pass: all three sections and the path of one file with both sets of findings.

One pass only for a trivial change or without subagents. Say which was done.

Turn the adjudicated findings into items with `severity`, `path`, `line`, `origin` (`introduced`, `pre-existing`), `status` (`confirmed`: a `defect`; `unconfirmed` or `not verifiable here`: a `question`), `blocks_reason` (who is harmed, how) and `blocks`, your judgement: true only if it must be fixed or answered before this merge. Unconfirmed blocks only with the failing path traced in code you read; pre-existing only if the change makes it worse (`worsens`: how); `not verifiable here` never (give any `requirement` it covers). `blocks: false` at High+ says why; an introduced Critical cannot be. Unverifiable and "not found" claims give `searched_in`.

## Judge

- A defect is a concrete failure the change causes or was meant to stop, traced in code you read (a readable broken requirement is one, even if the fix needs a fact you lack). An untraced suspicion is a question.
- Name every failing writer, caller and same-pattern site, changed or not. For a fix, search untouched files for what it replaced; for a secret, trace every sender, libraries included.
- High or above names who reaches the bad state (caller, writer or setting) with `path:line`; if none, it is unconfirmed. For a new entry point, a requirement or role check naming the actor is enough; an internal state needs a path. Rate by what that actor meets in ordinary use.
- Concerns about one unread source are one entry listing them; unread alone is no finding.
- A missing test, screenshot or run result is an advisory unless a requirement or gate demands it.
- Check a claim the result depends on ("fixed", "tested") at the revision that will run, such as the pinned dependency version.
- Every changed file is `reviewed`, `excluded-with-reason` or `blocked`; list the blocked ones in `unread`.

## The result: one command, every review

Write every item into one file and run `python <skill>/scripts/verdict.py --input review.json` (to publish, `publish.py` below instead). One round per merge request; a file is one delivery group.

```json
{"rounds": [{"snapshot": "<dir>", "head": "<its head>", "unread": [], "relies_on": [
    {"fact": "<what must be true>", "at": "<path>:12", "quote": "<words there>"}], "items": [
  {"type": "defect", "status": "confirmed", "blocks": true, "blocks_reason": "...", "origin": "introduced", "severity": "High", "path": "<file>", "line": 40, "title": "...", "issue": "...", "why": "...", "fix": "..."},
  {"type": "question", "status": "unconfirmed", "blocks": false, "search": ["<terms>"], "hits_checked": "<what they show>", ..., "fix": "<answer needed>"},
  {"type": "dependency", "mr": "group/lib!7", "why": "<what sets the order>"},
  {"type": "gate", "scope": "delivery", "title": "...", "basis": "<rule or fact read>", "clear": "..."},
  {"type": "advisory", "title": "...", "not_blocking_because": "..."}]}]}
```

`relies_on` lists every value, unit, rule or behaviour of other code the change needs but does not show: quote where it is settled (old version: `base:<path>:12`), or mark it `{"fact": "...", "status": "open", "item": 1}` (position in `items`, counted from 1) and raise it as a blocking finding, a `not verifiable here` one or a dependency, never a gate. A `dependency` goes in the round that waits; a `gate` needs a written rule (policy, issue, description or user). The script computes verdict, holds and approval: fix what it lists and rerun. Only `blocks` holds; the rest are comments. Report its block as written, then each finding, file coverage and reviewed head. A later round supersedes an earlier summary. Answer listed gates per round, not as `gate` items: `"gates": {"<id>": {"state": "met|unmet|unknown", "basis": "<fact or quote>"}}`; met without a basis is `unknown`.

## Write for the developer

Every finding, in chat and merge request:

**High: Short title** (Blocker, Critical, High, Medium, Low or Question)
**Issue:** what is wrong, with `path:line`.
**Why:** first, in one plain sentence, what a user or the business sees; then when it happens.
**Fix:** what to change.

One problem per finding. Use plain English for non-native readers: short sentences, common words, exact names from the code. Check that the fix works here and breaks no other user of what it changes. If it needs a fact you lack, say the result needed and ask for the fact. Summaries and messages too, in the user's or policy's format and language.

## Write only what was granted

Without permission, review read-only. If the script read the merge request, write and approve only with `publish.py`, never a connector. A grant covers only the repository, merge requests, operations and conditions the user named, follow-ups included. Publish after all findings are collected: add to the same file, per round, `"grant": {"operations": [...], "source": "<the user's words>"}` and `"operations"`, then run `python <skill>/scripts/publish.py --input review.json`.

Operations: `{"kind": "inline-discussion", "item": 1}` (a blocking finding), `{"kind": "top-level-note", "summary": true}` (rendered from the result; may be `{"fixed": [...], "notes": [...]}`), `reply` (`"thread": "T3"` with `"body"`, or `"item"` for a finding still not fixed), `resolve` (with `"reason"`, `"at"` and `"quote"`: see `references/rereview.md`), `reopen` (defect remains; then reply) and `approve` (only if the user named approval; if refused, the rest is still sent).

## Only when needed

`references/review-patterns.md` and `references/risk-overlays.md` (one-pass reviews), `references/implementation-compliance.md` (compliance asked, or requirements conflict), `references/project-policy.md` (a policy is named), `references/rereview.md` (earlier findings), `references/publication.md` (failed or connector write; any merge, issue update or message).
