---
name: forge-implement
description: Run a Forge work item's approved plan against the code, one task or phase at a time.
---

# Forge Implement

The user calls this to run a plan. Follow the shared
[workflow contract](../../shared/forge/references/workflow-contract.md) for
approval, stops, `progress.md` format, checks, retry, and the phase gate.

## 1. Find the plan

Look for a compact `plan.md` or a detailed `phases/` tree in `.forge/<work-item>/`
(or the repo's own convention). None found: backfill it by running
forge-plan — and whatever forge-plan itself needs to backfill first
(discover always; clarify only for open decisions). Let forge-plan's own
seven-factor assessment choose compact or detailed; do not preset or
suggest a mode. Collect the Goal, any open decisions with suggested
answers, the chosen mode with forge-plan's reason, and the plan path, then
show all of it in one message and ask "review or go?" once, per the shared
contract's one combined stop. Edit nothing before that answer. Re-show the
stop only if the answer changes the plan.

Done when: you have one plan to run, and the user said go.

## 2. Start the record

Create or read `progress.md`. List any other person's uncommitted changes as
"not mine" at the top and leave them alone. On a protected branch, follow the
shared contract's git rules before any file is touched; this is part of starting
the record, not a separate "go?".

Resume at the first checklist box that is not `[x]`. Files under its `changed:`
are yours; re-run its proof before trusting its state. Also reconcile every
`[x]` task's `commit:` field against git:

- `commit: pending`: a session stopped before its checkpoint. Return to step 5
  for it with a fresh "go?" before moving on.
- `commit: committed`: some commit must contain that exact `progress.md` state.
  If none does, report the mismatch and stop; do not auto-fix it.

Done when: `progress.md` has a baseline, every `[x]` is reconciled, and you know
where to start.

## 3. Do each ready task

A task is ready when everything in its `Depends on` is done. For each ready
task: read its packet plus the `phase.md`/`plan.md` facts it points to (its
own phase's control-plane invariants and scope — leave unrelated phases
unloaded), write a file under `changed:` before editing it, stay inside
`Write scope`, leave `Must not change` alone, and run its `Proof`. Test
first where the plan names a seam. Record `PASS`, `FAIL`, or `UNMEASURED`
with a reason.

If the code and plan disagree, a needed change falls outside `Write scope`,
or checks still fail after retries: mark the task `[!]`, block its
dependants, keep working other ready tasks, then stop and report. See
[failure recovery](references/failure-recovery.md) for each case.

When the plan's `commit_granularity` is `task`, a passed task is its own
commit checkpoint: run step 5 now, before starting the next ready task.

Done when: every ready task is `[x]` or terminally `[!]`.

## 4. Phase end (or end of a compact plan)

Run the shared [phase gate](../../shared/forge/references/workflow-contract.md):
full checks, review against the Goal and plan, second reviewer for high
risk (ask the human if none is available), at most two fix loops.

Done when: checks pass (or are accepted `UNMEASURED`) and no blocking finding
remains, or you have stopped to report one that does.

Under `commit_granularity: task`, a fix-loop change belongs to no task: record
it as its own `GATE-FIX` entry and give exactly those files their own step 5
checkpoint, never folded or amended into a task's commit. Otherwise the end
checkpoint covers it.

## 5. Commit checkpoint

One per task under `commit_granularity: task` (plus one per `GATE-FIX`),
otherwise one at phase end or at the end of a compact plan. A checkpoint's files
include this work item's still-uncommitted Forge artifacts, except those the
shared contract's Locations section says Forge never commits, another phase's
`progress.md`, and anything listed as "not mine"; a `GATE-FIX` checkpoint holds
only its own files. Show the summary, the files to be committed, and
`progress.md` and ask "go?"; commit only on that yes, because it writes to the
user's history under their name. Then mark these tasks `commit: committed`,
stage the checkpoint's files with `progress.md`, and commit.

- **Failure before the commit exists:** restore `commit: pending`, report the
  exact failure and that the staged copy still says `committed`, and claim no
  commit. A retry needs a fresh "go?".
- **Once it exists:** capture its SHA at once and check that SHA, not `HEAD`: its
  changed paths are exactly `progress.md` plus this checkpoint's files, and its
  `progress.md` marks exactly these tasks `commit: committed`.
- **If either check fails:** leave the commit and working tree as they are (no
  reset, amend, revert, recommit, or rewrite). Report the SHA, expected,
  observed, and the mismatch, and stop for explicit recovery direction; a plain
  yes to "go?" is not that.

Done when the checkpoint is recorded with both checks passed; or no commit exists
and `progress.md` reads `pending`; or an unverified commit is preserved and you
have stopped. Do not push.
