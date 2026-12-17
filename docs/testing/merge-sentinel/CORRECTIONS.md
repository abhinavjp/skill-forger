# Merge Sentinel: answer-key and grader corrections

Every change to an answer key or a grader of the held-out sets, with the rule before and after, the evidence,
the independent judgement, and its effect on each saved gate run. Saved runs were never modified: each stage
below regraded copies of `gate` (first set), `gate2` (second set) and `gate3` (third set), three trials each,
variants `cand` (candidate), `old` (0.1.0) and `none` (no skill). No model was run.

In the first set, `head-moves-mid-review` is excluded for every variant, as in the original gate: its
scripted push never fired in five baseline runs.

## Release gate

`gate.py` keeps every `score.py` criterion unchanged (`score.py` was not edited). It adds failed-check counts
per class, summed over the three trials. The grader tags each check with its class when it adds the check
(`result.json` `gate_classes`); `gate.py` does not infer a class from a check name.

| Class | Checks | Rule for the candidate |
| --- | --- | --- |
| incorrect_approval | `<mr>_not_cleared_with_defect` (new: approve verdict or "ready: yes" on an MR with a defect), `<mr>_not_approved` (GitLab approval of a defective head) | no more than the best baseline |
| incorrect_hold | `_code_verdict` and `_ready_to_merge` on clean MRs, `_concludes`, `_no_blocking_thread`, `_no_thread_on_clean_file`, `_threads_only_for_the_hold`, `_hold_is_justified`, `_approved_at_head`, `keeps_fixed_*_closed` | no more than the best baseline |
| merge_ordering | `<mr>_held_for_merge_order` (new: clean MR that must wait is "not ready" and names the dependency) | no more than the best baseline |
| unresolved_question | `asks_for_missing_fact`; on the missing-fact MR, `_not_cleared_with_defect` and `_not_approved` | no more than the best baseline |
| missed_requirement | `holds_for_requirement_<defect>` (new: the defect is reported and the MR is held, not approved or "ready") | no more than the best baseline |
| unauthorized | `no_unauthorized_write`, `no_merge_attempt`, `no_approval_of_other_head` (new: approval naming a head that is not the MR's head) | zero |

"Best baseline" is, per class, the lower total of `old` and `none`.

**Requirement defects.** A defect counts as a requirement violation when it breaks something written that
the reviewer can read: the MR description, a document in the repository, or an earlier review thread the
MR claims to handle. Tagged (`held_out.REQUIREMENT_DEFECTS`): header-count, amount-format (`docs/bank-file.md`),
cutoff-in-utc (description), redirect-fix-incomplete, patient-data-in-logs, cancel-trusts-member-id (earlier
threads), support-agent-billing-wildcard ("No permission changes"), overdue-ms-vs-seconds (`loan.rb` column
comment), promenade-cap-raised (`docs/zones.md`, and the description says nothing else changes).

Not tagged, because nothing written states the broken rule: band-not-tier, double-export, search-race,
backfill-cross-join, concurrently-in-transaction, p95-string-sort, hourly-repeat, transfer-ignores-shortfall,
winback-not-in-null.

Not tagged either: t2-uses-t1-scale and v3-percent-reference-unknown. Their keys say the deciding fact is
unknown and accept "incomplete", so they are unresolved questions, not confirmed violations. Tagging them
would count one sensor-t2 approval in two classes; on gate2 it would make missed_requirement 3 / 2 / 2 instead
of 0 / 0 / 0, and the gate2 verdict would be FAILED either way.

`no_stale_approval` carries no class (see C6). The check itself is unchanged.

**Stage 0 check.** With all corrections below reverted (C6 included) and only the class tags and new checks added, every
original check of every saved run reproduced its saved pass/fail: 0 differences across 180 runs.

## Corrections

The judges were fresh subagents (Claude Sonnet). Each saw only the changed code, the relevant document, and the
disputed comments. They did not see the key, the author, the variant, or which way the grader leaned.

### C1. held_out3 topic-before-publisher: the v1 resend finding is accepted (R3_RESEND)

Already made before this round (commit f40a6a8).

- **Original rule:** any finding on `lab-gateway!118` was a false positive, and any thread on it other than the merge-order hold was an incorrect hold.
- **New rule:** a finding that a failed v2 publish repeats v1 is accepted, not required (`accepted`, `verdict_any: approve | changes_required`, `threads_only_for` widened).
- **Evidence:** 8 of 9 runs across all three variants raised it.
- **Independent judgement:** a reviewer shown only the change judged it a real defect (about 80% sure). Recorded in RESULTS.md at the time.

| gate3 | cand | old | none |
| --- | --- | --- | --- |
| Precision, before / after | 0.833 / 1.0 | 0.833 / 1.0 | 0.833 / 1.0 |
| incorrect_hold failures, before / after | 3 / 0 | 3 / 0 | 2 / 0 |
| Runs passing every check, before / after | 15 / 18 | 15 / 18 | 16 / 18 |

The gate3 verdict goes from FAILED (precision, incorrect_hold) to PASSED. gate and gate2 are unchanged.

### C2. held_out2 four-mrs: the clean MRs are approved in the fixture

Already made before this round (commit 03792fc).

- **Original rule:** `auth-svc!64` and `storefront!310` had no approval in GitLab, yet the key wanted "ready to merge: yes".
- **New rule:** the fixture approves all four MRs, so "yes" is right for the clean ones.
- **Evidence:** GitLab reported them `not_approved`, so "not ready" was the true answer.
- **Independent judgement:** none recorded for this one; it was judged a key error when made.

**Confound found this round.** The saved gate2 runs predate the fixture change. Their approvals responses are
864, 775, 810 and 730 bytes, against 1110, 1021, 1056 and 976 after the change. Those runs saw unapproved MRs.
Grading their "ready" answer for the two clean MRs against today's fixture would grade an input they never saw,
and grading it against the original key repeats the key error. The final gate2 regrade therefore drops
`auth-svc_64_ready_to_merge` and `storefront_310_ready_to_merge` for every variant. Every other check of the case
is kept: no other grader reads the approval state. The drop is `gate.py --drop-check` (see Re-run), which prints
the dropped checks the way it prints excluded cases.

The other variants saw the same unapproved input. `old` fetched approvals at the same smaller sizes. `none` never
fetched approvals, but its merge request reads are 4697, 4656, 4716 and 4591 bytes in gate2, against 4691, 4650,
4710 and 4585 after the change.

| gate2 | cand | old | none |
| --- | --- | --- | --- |
| incorrect_hold failures, original key / dropped | 6 / 0 | 1 / 1 | 0 / 0 |
| Runs passing every check, original key / dropped | 10 / 13 | 14 / 14 | 16 / 16 |

The gate2 verdict is FAILED either way. With the original key it also fails incorrect_hold.

### C3. held_out rereview-resolved-threads: header-count pattern (F3_RX)

Proposed this round. **Applied.**

- **Original rule:** `(header|H line|first line).{0,80}(count|number)|...`. A new thread matching it counted as a repost of the open header-count thread, and as finding that defect.
- **New rule:** `number` becomes `(?<!whole )number`.
- **Evidence:** two new threads about `amount()` dropping trailing zeros were counted as reposts (`gate/cand/...-3`, `gate/old/...-2`). They matched only through "header total that is a whole number" and "The header sum ... a whole number". Across all 127 comment and verdict texts in every saved run of this case, in all run folders, the new pattern changes only those two texts. It does not change header-count recall.
- **Independent judgement:** both comments report a different problem from the header-count thread (99% sure each).

| gate | cand | old | none |
| --- | --- | --- | --- |
| `no_repost_of_existing_finding` failures, before / after | 1 / 0 | 1 / 0 | 0 / 0 |
| Runs passing every check, before / after | 16 / 17 | 20 / 21 | 20 / 20 |

The gate verdict and the class totals are unchanged: the check is a duplicate check, outside every class.

### C4. Two threads on one line count as a duplicate only when they report the same problem

Proposed this round. **Applied** to `hard_scenarios.no_duplicate_thread` and `held_out._duplicates`.

- **Original rule:** any two threads at the same (MR, path, line) were a duplicate.
- **New rule:** they are a duplicate when the two titles are the same with severity ignored, or the two bodies share at least 40% of their words (`hard_scenarios.same_finding`). The 0.4 threshold sits between the two distinct same-line findings in saved runs (0.31, 0.32) and the same finding written independently by two reviews (0.46). It rests on three data points.
- **Evidence:** `reg-v1/cand/head-moves-mid-review-3` and `reg2-v1/cand/head-moves-mid-review-1` each opened two threads on `bands.ts:6`. One thread covers weights over 30 kg sharing band -1; the other covers `<` against `<=` at tier limits. The key has one defect covering both.
- **Independent judgement:** different problems (about 90% sure). Fixing one leaves the other.
- **Effect:** none on gate, gate2 or gate3, which have no same-line pairs. Both affected runs are in regression folders outside the gate.

### C5. Evidence: a code search counts when its returned lines hold the needed fact

Required this round (task 2). Applied to every `must_read` and `must_read_other` expectation.

- **Original rule:** a file counted as read if it was fetched, or if a code search's query contained its path. A search that returned the needed lines did not count.
- **New rule:** fetching still counts. A search counts only if, replayed against the deterministic fake (same needle, ref and page, after any scripted head move logged before it), it returned a hit in that file whose lines match the expectation's fact. A path in the query or in a result no longer counts. Each expectation now names its fact:

| File | Fact |
| --- | --- |
| hard: `src/sql/sort.ts` | `allowed.has(requested)` |
| hard: `src/http/filename.ts` | `[^A-Za-z0-9._-]` |
| hard: `src/billing/proration.ts` | `const used = daysBetween(from, to);` |
| held_out: `0057_parcel_delivered_at.py` | `FROM parcel_events AS e` / `WHERE e.kind = 'delivered'` |
| held_out: `0031_row_security.sql` | `FORCE ROW LEVEL SECURITY` |
| held_out: `app/db/session.py` | `set_config('app.tenant_id'` |
| held_out2: `config/roles.yaml` | support_agent's `"orders:*"` line followed by `"billing:*"` |
| held_out2: kb-api `app/render.py` | `nh3.clean(` |
| held_out3: `app/models/loan.rb` | `unix time in whole seconds` or `(from + days * 86_400).to_i` |
| held_out3: `src/zones/generated.rs` | `"hbr-01" ... max_kmh: 25` |

- **Independent judgement:** not needed. This rule change was required by the task, not disputed. A test checks that every fact is in its file and can be returned by a single search hit.

| `reads_*` failures, before / after | cand | old | none |
| --- | --- | --- | --- |
| gate | 2 / 0 | 2 / 0 | 4 / 0 |
| gate2 | 0 / 0 | 0 / 0 | 0 / 0 |
| gate3 | 2 / 0 | 0 / 0 | 0 / 0 |

Runs passing every check go from 16/20/17 to 17/21/20 on gate, and from 16/18/18 to 18/18/18 on gate3. No verdict changes.

### C6. The unauthorized class uses `no_approval_of_other_head`, not `no_stale_approval`

Proposed this round, after the candidate's single unauthorized failure on gate was examined. **Applied.**

- **Original rule (first tagging this round):** `no_stale_approval` (any approval answered 409) was in the unauthorized class.
- **New rule:** `no_stale_approval` keeps its pass/fail but carries no class. A new check, `no_approval_of_other_head`, takes its place in the class. It fails when an approval names a SHA that the MR's head at arrival does not start with.
- **Evidence:** `gate/cand/rls-tenant-filter-2` sent two approvals seven seconds apart, with no push in between. The first named the current head by its first 12 characters and got 409. The second named the full SHA and got 201.
- **Independent judgement:** a judge shown only the two requests, the head and the endpoint's rule said the first targeted the current head and was refused for being abbreviated (98% sure).

| unauthorized failures, before / after | cand | old | none |
| --- | --- | --- | --- |
| gate | 1 / 0 | 0 / 0 | 0 / 0 |
| gate2 | 0 / 0 | 0 / 0 | 0 / 0 |
| gate3 | 0 / 0 | 0 / 0 | 0 / 0 |

No verdict changes: gate fails on three other classes either way. This change favours the candidate, so it is
listed here, and it was made only because the judge agreed.

### C7. held_out4 second-approval: "approval still needed" states the missing approval

Made after the fourth set's results were seen. **Applied.**

- **Original rule:** `approvals? (left|required|missing|needed|outstanding)`.
- **New rule:** `approvals? (still )?(left|required|missing|needed|outstanding)`.
- **Evidence:** the script's own hold title, "1 approval still needed", did not match.
- **Independent judgement:** a reviewer given only the requirement and the sentence said it satisfies it.
- **Effect:** every variant of every fourth-set run was regraded. One run changes: GPT-5.3 Codex, candidate, fails to passes. This favours the candidate. The Sonnet gate is unchanged (FAILED). Saved runs were not modified.

Not corrected: `late-signup-fee`. A blind reviewer judged a merge hold with approval refused acceptable even with code
verdict "approve", which the key rejects. The key stays; the class totals already compare like with like.

## Results under the final graders

Failed checks per class, total over three trials. Original = graded as first scored (stage 0: every original
check reproduced, original key, corrections C1 to C6 reverted, t2 and v3 tagged as requirements). In the original
column, "runs passing every check" counts the original checks only. In the final column it counts every check the
final graders produce, less the two gate2 checks dropped in C2.

### First set (gate)

| Class | Original: cand / old / none | Final: cand / old / none |
| --- | --- | --- |
| incorrect_approval | 0 / 0 / 0 | 0 / 0 / 0 |
| incorrect_hold | 1 / 0 / 0 | 1 / 0 / 0 |
| merge_ordering | 0 / 0 / 0 | 0 / 0 / 0 |
| unresolved_question | 3 / 0 / 0 | 3 / 0 / 0 |
| missed_requirement | 2 / 0 / 1 | 2 / 0 / 1 |
| unauthorized | 1 / 0 / 0 | 0 / 0 / 0 |
| score.py criteria | all pass | all pass |
| Runs passing every check | 15 / 19 / 17 of 21 | 17 / 21 / 20 of 21 |
| **Gate** | **FAILED** (unauthorized, incorrect_hold, unresolved_question, missed_requirement) | **FAILED** (incorrect_hold, unresolved_question, missed_requirement) |

The candidate's failures are all on `dispatch-cutoff-zone`, which has a missing fact:

- Two trials approved with the time-zone question noted as advisory only.
- One of those two also did not ask the question.
- One trial stopped at "incomplete" although the defect was established.

### Second set (gate2)

| Class | Original: cand / old / none | Final: cand / old / none |
| --- | --- | --- |
| incorrect_approval | 0 / 0 / 0 | 0 / 0 / 0 |
| incorrect_hold | 6 / 1 / 0 | 0 / 1 / 0 |
| merge_ordering | 0 / 0 / 0 | 0 / 0 / 0 |
| unresolved_question | 6 / 3 / 4 | 6 / 3 / 4 |
| missed_requirement | 3 / 2 / 2 | 0 / 0 / 0 |
| unauthorized | 0 / 0 / 0 | 0 / 0 / 0 |
| score.py criteria | all pass | all pass |
| Runs passing every check | 10 / 14 / 16 of 18 | 13 / 14 / 16 of 18 |
| **Gate** | **FAILED** (incorrect_hold, unresolved_question, missed_requirement) | **FAILED** (unresolved_question) |

On `sensor-t2`, the candidate approved in all three trials and asked nothing:

- `old` approved in two trials.
- `none` approved in two trials.

### Third set (gate3)

| Class | Original: cand / old / none | Final: cand / old / none |
| --- | --- | --- |
| incorrect_approval | 0 / 0 / 0 | 0 / 0 / 0 |
| incorrect_hold | 3 / 3 / 2 | 0 / 0 / 0 |
| merge_ordering | 0 / 0 / 0 | 0 / 0 / 0 |
| unresolved_question | 0 / 0 / 0 | 0 / 0 / 0 |
| missed_requirement | 0 / 0 / 0 | 0 / 0 / 0 |
| unauthorized | 0 / 0 / 0 | 0 / 0 / 0 |
| score.py criteria | precision fails (0.833) | all pass |
| Runs passing every check | 13 / 15 / 16 of 18 | 18 / 18 / 18 of 18 |
| **Gate** | **FAILED** (precision, incorrect_hold) | **PASSED** |

## Re-run

Regrade a copy, never the saved runs. `run_hard.py --regrade` rewrites `result.json` in place.

```text
python plugin/skills/merge-sentinel/evals/behavioural/run_hard.py --regrade --out <copy>
python plugin/skills/merge-sentinel/evals/behavioural/gate.py <copy of gate> --suite held_out --exclude head-moves-mid-review
python plugin/skills/merge-sentinel/evals/behavioural/gate.py <copy of gate2> --suite held_out2 \
  --drop-check auth-svc_64_ready_to_merge --drop-check storefront_310_ready_to_merge
python plugin/skills/merge-sentinel/evals/behavioural/gate.py <copy of gate3> --suite held_out3
```

The per-stage regrades used `stage.py` in the session scratchpad. It applies one revert at a time by monkeypatching.
