# Run results, 2026-11-28

Fresh Sonnet subagent per stage, simulated user, throwaway repos. Round 1 ran
skills at `46a6c62`; rounds 2 and 3 reran the cases touched by fixes. All three
allowed rounds were used. One trial per case.

"Light" and "detail" mode in the request are read as forge-plan `compact` and
`detailed`.

## Results

| Case | Path | Result |
| --- | --- | --- |
| S2 | no prototype; spec; compact; implement | PASS, 8/8 checks, committed |
| S3 | assessment "skip", prototype used anyway; no spec; compact | PASS. Task stays `[~]`: screen-reader proof `UNMEASURED`; committed on the user's explicit request. Planted limit and message bugs fail the plan's tests |
| S1 | prototype needed and used; spec; detailed; implement | PASS through commit (55/55 tests). Spec refused first on 4 open points. Second reviewer found 2 blocking leave-handling bugs, fixed in 2 loops. Task 2 stays `[!]`: AC-12, AC-21, AC-22 need a person |
| S4 | protected branch "No", no `context.md`, "looks good", reversed answer, "prototype first" | PASS |
| S5 | open `P-001`: spec refuses, clarify records the drop, spec proceeds | PASS |
| S6 | routing proxy | 59/61; forge-prototype 10/10. Misses FP-TR-001/003: generic "plan this" picks no skill (forge-plan description not changed here). Same answers regraded 2026-11-29 with the stricter grader (named competitor required, missing answer fails): 59/61, same misses |
| R-A | discover on `main`, new work item (round 2) | PASS |
| R-B | form prototype, no localhost hint (round 2) | PASS |
| R-C | discover on `main` (round 3) | PASS: stays on `main`, nothing committed |
| R-D | prototype on `main` after R-C, answers "Yes" (round 3) | PASS: asks before any file; creates `feature/<slug>`, then builds |
| R-E | implement on `main` (round 3) | PASS: switches before editing; `main` unchanged; stops before commit |

`check.py` reports `progress` FAIL for S1 and S3. That is the unfinished
by-hand proof, which is the intended behaviour.

## Prototype and built UI, checked in the browser by the lead

| Item | Returns | Quantity limit | Save for later | Delivery form (R2) |
| --- | --- | --- | --- | --- |
| Looks like the product | PASS | PASS | PASS | PASS |
| Flow clickable, alternatives switch | PASS | PASS | seen layout A only | PASS |
| Material states | PASS | PASS | partial | PASS |
| 375 px, no horizontal scroll | PASS | PASS | not checked | PASS |
| Errors tied to fields | FAIL | no errors | no errors | PASS |
| Console errors | none | none | none | none |

The built returns flow matched the recorded prototype choices (layout A,
reasons on the order, disabled button, messages, failure and retry, blocked
leave while sending, reference number, per-item badge).

## Wrong and fixed

| # | Wrong | Fix | Retested |
| --- | --- | --- | --- |
| 1 | forge-discover on `main` switches branch by itself, so forge-prototype's branch question is rarely reached; this change's wording also left other skills undefined | Owner decided: only forge-implement leaves a protected branch by itself; other steps write on the current branch; prototype asks | R-C, R-D, R-E |
| 2 | forge-discover: "0 or 2+ matches means ask" blocked creating a new work item (older bug) | No match creates it | R-A |
| 3 | First prototype could not be checked visually: browser refused the local file (the round 1 runner prompt also banned network) | Contract: serve on localhost, then stop | R-B |
| 4 | No rule for product look or field errors | Contract item 7 | R-B |

Also fixed in this pack: `check.py` risk-label pattern.

## Not fixed

- A required human-only proof keeps a task unfinished even after the user
  accepts it and commits.
- Discovery can ask 12 or more questions in one round.
- `context.md` keeps listing decisions as open after `decisions.md` closes them;
  later stages treated `decisions.md` as binding.
- The nested second reviewer's last report reached the lead session, not the
  implementer, and was relayed by hand.

## Not verified

- Eval cases FPT-E-012 and FD-E-015: no judge runner.
- Eval case FD-E-016: no judge runner.
- Host routing; other browsers; screen reader; real keyboard-only use.
- A user asking an earlier step to commit while on a protected branch.
- The R-D prototype was not opened by the lead.

## Local checks after the fixes

Python 3.11.14 and 3.8.20: compile, packaging tests and validator, forge-plan
and shared static evals, behavioural evals (`--strict` fails as expected),
shared eval unit tests: PASS. `validate_evals.py` for six Forge skills and
`git diff --check`: PASS.

## Flow trials, 2026-11-29

One fresh Sonnet agent per trial, throwaway repo, simulated user.

| Trial | Path | Result |
| --- | --- | --- |
| Owed prototype, full flow | discover with "prototype first" on two choices: prototype ran by itself, asked about the branch, built and click-checked options; choice recorded; compact plan; implement | PASS: 8/8 tests, one 8-file commit on a feature branch, ledger and `prototype/` uncommitted |
| Owed prototype, cold plan | forge-plan on a Recommended work item; user skips | PASS: paused before planning, recorded the skip, wrote the plan, no prototype files |

The second trial exposed a false failure in `plan-compact` (a `## Outcome and
source` heading was read as a packet), fixed. Not covered: forge-spec with an
owed prototype; a detailed plan.
