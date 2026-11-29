---
name: forge-prototype
description: Forge work item prototype step. Builds a disposable clickable UI for an open UX question in an existing `.forge` work item, logs it in the prototype ledger, and hands choices to forge-clarify. Not for generic quick prototypes or UI design.
---

# Forge Prototype

Runs when a prototype is owed or the user asks for one. Follow
the shared [workflow contract](../../shared/forge/references/workflow-contract.md)
for work-item identification, approval, stops, locations, and git rules.

## 1. Check the input

Identify exactly one work item (0 or 2+ matches: ask). With no `context.md`,
write nothing, say forge-discover must run first, and stop. Backfill nothing.
Read `context.md`, `decisions.md` if present, and any `spec.md`, screenshots,
existing UI, issue links, or example data. A missing prototype assessment does
not block. If it says "skip" and the user still wants one, record the limited
purpose in the ledger header. If the user skips an owed prototype, have
forge-clarify record that and ask what it held, then return to the step that
was waiting.

Done when: one work item and the UX questions to answer are known.

## 2. Ask before the first file on a protected branch

Before the first file of either kind (ledger or `prototype/`), if the current
branch is protected (the shared contract's git rules), ask once whether to switch
to a new branch, saying that forge-implement will later run on and commit to that
branch. Ask again in a new session while the branch is still protected. Only the
user's reply to this question answers it; an earlier "go" does not.

- Yes: create and switch to a branch named by the repo's convention and verify
  it is current. On any failure, stop, report it, and touch no file.
- No: write on the current branch. The files stay uncommitted and carry over when
  forge-implement creates its own branch.

Unprotected branch: no question.

Done when: the branch is settled.

## 3. Build and record

Work in the repo's artifact location, else `.forge/<work-item>/`. Each decision
waiting for this prototype (held in the assessment, or marked "prototype first")
is a question for it: give it its own ledger entry and build its materially
different options, switchable, so the user compares before choosing. One the user
has already answered needs only that design. With none waiting, start with one
question and a minimal design. Offer further alternatives only for real
tradeoffs.
Before building, read the [prototype contract](references/prototype-contract.md).

- `prototype/`: one disposable runnable folder.
- `prototype-decisions.md`: the ledger, written only by this skill. First line:
  `Non-binding. The binding record is decisions.md.`

```markdown
### P-001 — <specific interaction question>
- Scope: <actor / journey / screen / state>
- Alternatives: <materially different options; not manufactured>
- Observation: <what was shown or tested, understandable without opening the folder; evidence path; PASS | FAIL | UNMEASURED with reason>
```

`P-###` ids are sequential, one above the highest in the ledger or
`decisions.md`; there is no status field. A revised question or changed answer
gets a new entry whose heading ends `(replaces P-001)`; never rewrite one. After a
decision, a behaviour change gets a new entry naming the recorded decision it
may affect.

Done when: each question has a runnable prototype and a ledger entry.

## 4. Review and hand off choices

Show the prototype and ask each question. Approving a prototype covers that
artifact only, never implementation, a commit, or a later stop. Never call a
design approved because you finished it, checks passed, or nobody objected.

When the user states a choice, confirms an earlier answer, or drops a
question, run
[forge-clarify](../forge-clarify/SKILL.md) inline: read its `SKILL.md` and
follow it with the candidate decision, its alternatives, and every `P-###` for
that question. Only forge-clarify writes `decisions.md`. Say it recorded the
choice only after re-reading that file, then return here. If a choice conflicts with `spec.md`,
show both sides as a blocker; after clarify records the user's resolution, the
user re-invokes forge-spec.

Once recorded, have forge-clarify ask any decision this unblocked, then continue
the step that was waiting on this prototype, if any.

Done when: each question is answered and recorded, or you have reported the
conflict, unusable environment, or failed check that blocks truthful progress.

Never commit or push; the user may commit these files by hand. Never edit
production source.
