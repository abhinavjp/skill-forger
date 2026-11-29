# Forge shared contract

Every Forge skill points here instead of copying these rules. Terms (work
item, high risk, go, stop, blocker, backfill, second reviewer) are defined in
root `CONTEXT.md` and used as-is.

## How to read these rules

They set limits and the file formats other stages read. How you investigate,
design, ask, write, and test inside them is your judgment. Scale every artifact
to the change and leave out optional sections with nothing in them. Fixed
formats other stages read (packet headings, Goal keys, checklists, ledger
entries) keep every field; write `none` in an empty one.

## Lifecycle and backfill

Order: discover -> clarify -> [prototype when owed or asked, then clarify its
choices] -> spec -> plan -> implement. Every Forge skill is model-invocable, and the user can call one by
name; stops, not invocation, are the safety control.

"Run a skill" means: read its `SKILL.md` and follow it. This works the same
whether the user typed the invocation or another skill is backfilling it.

If a skill needs an input that is missing:
- Always run forge-discover first. It writes the Goal.
- Run forge-clarify only if discover (or the current skill) found open human
  decisions.
- Never auto-run forge-spec. Plan and implement work from `context.md` and
  `decisions.md` when no `spec.md` exists.
- forge-prototype backfills nothing. With no `context.md` for the work item it
  writes nothing, says forge-discover must run first, and stops.

A prototype is **owed** when the prototype assessment in `context.md` says
Recommended and the user has not skipped it, until `decisions.md` holds a record
citing a `P-###` for each decision under `Held for the prototype:` (at least one
such record when none is listed). Run forge-prototype before forge-spec or
forge-plan while one is owed. The user may skip it in their own words;
forge-clarify records that.
While it is owed, a held decision without such a record is not asked or given a
suggested answer until the prototype has shown its options. An answer the user
gives unprompted is recorded and ends that hold; the prototype still shows it and
the confirmation is recorded with its `P-###`. A skip ends every hold, and
forge-clarify then asks the ones still open.
A `P-###` in `prototype-decisions.md` that no `decisions.md` record cites is an
open human decision: settle it before forge-spec, forge-plan or forge-implement
goes on.

## Approval

The user's own words are approval. "Go", "implement the plan", "looks good",
or similar means proceed. There are no hashes, approval records, or scripts
that decide this.

Exception: in a forge-prototype review round, a general "looks good" means
continue the review; it approves that prototype artifact only, chooses no
alternative, and records no decision.

Likewise, accepting suggested answers in bulk ("accept all", "go") does not
pick or drop a `P-###` choice or skip an owed prototype: the user has to name
it. Record the other answers and ask about that one.

A backfilled artifact is shown once, with "review or go?", and the skill
waits. Going ahead before that answer is a bug, not a shortcut.

## Stops

Stop and wait for the user at:
- the one combined backfill stop (see below),
- before every commit,
- before forge-prototype writes its first file while the current branch is
  protected (see [forge-prototype](../../../skills/forge-prototype/SKILL.md)),
- any blocker (see [Conflict rule](#conflict-rule) and CONTEXT.md's
  definition of blocker).

Do not push: delivery is the user's call. A "go" covers its own stop only.

## One combined stop

When a skill backfills more than one thing before it can start, show all of
it in one message: the Goal, open decisions with suggested answers, the mode
chosen (compact/detailed), and the plan path if one exists. Ask once. Only
redo and re-show this stop if the user's answer changes the plan; otherwise
move on.

## Conflict rule

When `context.md`, `decisions.md`, `spec.md`, and the plan disagree, that is a
blocker. Show both sides plainly. The user decides which one is right. Fix the
file that was wrong; do not guess or split the difference. `context.md`'s open
list shows what was open at discovery: an item `decisions.md` has since
answered is closed, not a conflict.

## Locations

An existing repo convention for where Forge artifacts live wins. Otherwise use
`.forge/<work-item>/`, committed. `progress.md` is committed together with the
phase it records. Exception: the prototype ledger `prototype-decisions.md` and
the `prototype/` folder are working artifacts that Forge never commits; the
user may.

| Artifact | Sole writer | Role |
| --- | --- | --- |
| `context.md` | forge-discover | Goal, evidence, open decisions, prototype assessment |
| `decisions.md` | forge-clarify | The only binding decision record |
| `prototype-decisions.md` | forge-prototype | Non-binding ledger of prototype observations |
| `prototype/` | forge-prototype | One disposable runnable folder |

## Git rules

- Commit to the current branch unless it is protected (the default branch,
  `main`, `master`, `develop`, `release/*`, or host-protected). Do not commit
  to a protected branch: others build on it.
- Only forge-implement leaves a protected branch by itself. Before touching any
  file it creates a branch (by the repo's naming convention, if any), switches
  to it, and verifies it is current; a name that was only suggested protects
  nothing. The switch is not one of the [Stops](#stops). If any part fails, it
  stops, reports the exact failure, and touches and commits nothing.
- Apart from forge-prototype, which asks before its first file (its step 2),
  every other Forge skill writes on the current branch and does not switch. If
  the user asks one to commit while the branch is protected, create, switch, and
  verify as above first.
- Only forge-implement offers a commit, and its checkpoint picks up the earlier
  Forge files. The other skills commit when the user asks.
- If the user gives a new naming convention, ask to save it (default:
  `docs/contributing/git.md`, with one pointer line in root `AGENTS.md` or
  `CLAUDE.md` if either exists) and say why: later agents and people use the
  same names.

## progress.md format

One `progress.md` per compact plan, and one per `phases/NN/` in a detailed
plan. Checklist per task:

```markdown
- [ ] TSK-01 <title>      # todo
- [~] TSK-02 <title>      # doing
- [x] TSK-03 <title>      # done
- [!] TSK-04 <title>      # blocked
  - check: <command> -> PASS | FAIL | UNMEASURED
  - changed: <files this task touched>
  - deviation: <what differed from the plan, or "none">
  - commit: pending | committed
  - accepted: "<user's words>"   # only for an UNMEASURED check the user accepted
- [x] GATE-FIX <phase or plan name>   # phase-gate fix loop, task granularity only
  - changed: <files the fix loop touched>
  - commit: pending | committed
```

`GATE-FIX` records a phase-gate fix-loop change made under
`commit_granularity: task`, where the change belongs to no single task.
It gets its own checkpoint (never folded into or amended onto a task's
commit) and follows the same `pending`/`committed` rule as a task. Under
`commit_granularity: phase` (or a compact plan), no `GATE-FIX` entry is
needed: the single end-of-phase checkpoint already covers fix-loop
changes together with everything else.

`commit` is `pending` (done, not committed) or `committed` (the commit that
carries this line also carries the task's changes). It holds no commit id, since
a commit cannot contain its own hash; `git log` finds it. forge-implement owns
resume and commit verification; trust `committed` only after both.

List other people's uncommitted changes at the top of `progress.md` as
"not mine". Never edit, stage, or commit them.

## Checks

A check is exactly `PASS`, `FAIL`, or `UNMEASURED`. Only `PASS` counts as
passing. `UNMEASURED` always carries a reason and does not satisfy a required
check by itself. The user may accept a named `UNMEASURED` check in their own
words: it stays `UNMEASURED`, `progress.md` records `accepted:` with those
words, and the task may be marked done. Run every check you can run instead of
asking for acceptance. A `FAIL` cannot be accepted.

## Retry

A transient failure may retry, up to a small fixed limit. A deterministic
failure may retry only after something relevant actually changed (code,
config, or environment) — not by repeating the same action. Do not retry a
failure you cannot classify; report it instead.

## Blocked task blocks dependants

If a task is blocked (`[!]`), every task that depends on it is blocked too.
Keep working on other ready tasks whose dependencies are still met; stop and
report once nothing else is ready.

## Phase gate

At the end of each phase (or at the end of a compact plan): run its checks,
then review the diff against the Goal and the plan. High risk needs a
second reviewer (root `CONTEXT.md`); with none available, ask the human
to review. Fix findings, re-run affected checks, and re-review — at most two
fix loops. If it still is not clean after that, stop and report to the user
rather than looping again. An accepted `UNMEASURED` check (see
[Checks](#checks)) does not block the gate; report it as accepted. Stop before
the commit that follows.
