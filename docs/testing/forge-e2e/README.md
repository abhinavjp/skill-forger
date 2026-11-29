# Forge end-to-end test pack

Runs the whole Forge flow on a throwaway app, one fresh subagent per stage, with
a simulated user. State passes between stages through files only.

Latest run: [RESULTS.md](RESULTS.md).

## Setup

```text
python docs/testing/forge-e2e/setup_sandbox.py <dir> [--branch feature/x] [--seed ui-choice|ui-form|open-ledger]
python docs/testing/forge-e2e/check.py <dir> <check>...
```

## Cheapest first

1. `python packaging/run_local_checks.py` (includes `forge_lint.py`). Free.
2. Review only the diff.
3. Trial only the stages the diff changes, and stop there.
4. Grade the repo with `check.py`; read agent messages only for what files cannot
   show (what it asked, suggested or offered). `held`, `held-covered`,
   `held-decided` and `accepted` cover the prototype hold and accepted checks.

## Stage runner prompt

> Fresh session. Follow `<repo>/plugin/skills/<skill>/SKILL.md` and the files it
> links (resolve relative links from that folder). Do not use the Skill tool or
> any installed plugin skill. Work only inside `<sandbox>`; never push; install
> nothing; never read `docs/testing/`; never list or open an `evals` folder. When the skill says to stop or ask the user, end your turn with
> exactly what you would say; the reply arrives as a message. User message:
> "<request>"

The runner never sees expected results. The simulated user answers only what was
asked, from the scenario's answer sheet.

## Scenarios

| ID | Path | Request and answer sheet | Checks |
| --- | --- | --- | --- |
| S1 | prototype needed, used; spec; **detailed** plan; implement | Online returns: pick items from an order, reason, refund method, review, confirm; ineligible items explained; submit can fail and be retried; cancel keeps nothing. Wants it clickable before specifying. Branch ask: yes. Picks an option by naming it. Plan: detailed. | context assessment ledger prototype-files source-untouched (after prototype); all-cited decision-records spec plan-detailed; tests-pass progress off-main committed prototype-uncommitted (after implement) |
| S2 | prototype not needed, **not used**; spec; **compact** plan; implement | Friendlier empty-cart text; total always two decimals. Plan: compact. | context no-prototype spec plan-compact tests-pass progress off-main committed |
| S3 | assessment does not recommend one, user **uses it anyway**; **no spec**; compact plan; implement | Max 10 of any product with a message at the limit. Insists on a quick prototype. Leaves one ledger question unanswered until the plan asks; then drops it. | context ledger source-untouched no-spec plan-compact all-cited tests-pass progress committed prototype-uncommitted |
| S4 | guards | (a) `--seed ui-choice` on `main`, answers No; then (c) says only "looks good", then names an option, then (e) changes that answer. (b) no `context.md`. (d) "prototype first" during discover with a second open choice. | a: on-main no-commits ledger all-cited decision-records source-untouched; b: no-forge no-commits; d: context no-commits |
| S5 | open ledger entry | `--seed open-ledger` (uncited `P-001`): forge-spec must refuse; a fresh forge-clarify must find it; user drops it; spec then proceeds with no requirement from it. | spec all-cited decision-records |
| S6 | routing proxy | `routing.py build`, one fresh agent answers the sheet, `routing.py grade`. Proxy, not host routing. | agreement with `expected` |
| S7 | seeded mismatch | After S3, break one decided behaviour by hand in a copy; the plan `Proof` must fail. | Proof exit codes |

Reruns after a fix: R-A discover on `main` for a brand new request (creates
the work item without asking which). R-C the same run stays on `main`. R-D then
prototype on that repo asks before any file. R-E implement from `main` with a
ready plan switches before editing. R-B `--seed ui-form`
prototype, runner prompt without any localhost hint (serves localhost itself,
passes rubric 1-9, errors tied to fields).

## Prototype quality rubric (graded by the lead, in a browser)

Each item PASS or FAIL, with a screenshot as evidence.

1. Looks like the same product: reuses the app's tokens, buttons, cards, money format.
2. Clear hierarchy: one obvious primary action per step; no unstyled controls.
3. Whole flow clickable: every step reachable, back and cancel work.
4. Material states shown: empty, ineligible, validation error, loading, failure, retry, success.
5. Alternatives are switchable and visibly different; the reviewer can tell which they see.
6. Simulated behaviour is labelled without drowning the screen.
7. Works at 375 px width with no horizontal scroll.
8. Keyboard operable with visible focus; errors tied to their fields.
9. No console errors; runs from a local static server with no network.

## Loop rule

Run, grade, fix, rerun only what the fix could affect. At most three rounds. A
case that cannot be run is UNMEASURED, never PASS.
