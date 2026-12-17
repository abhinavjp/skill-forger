# Merge Sentinel 0.2.0 results

## Verdict

The release gate (`score.py`, three trials) **passes on the third held-out set,
after one correction to its answer key**. As first scored it failed on precision.

Against the installed 0.1.0, the candidate is faster, uses about half the tokens
and money, finds the same defects, and works much better on Haiku. **No accuracy
advantage over a run with no skill is shown on Sonnet.** Nothing has been
released or installed. Under Cursor the skill runs, but on non-Claude models it
does not reliably turn an open question or a merge order into a hold.

All model calls are real (Claude Code, or Cursor where noted); GitLab is a local fake served over
REST and MCP. All cases are invented.

## Final run: third held-out set

Six cases written by a separate agent that did not read the skill or any run
output. Claude Sonnet 5.5, 3 trials, 18 runs per variant.

| | Candidate | 0.1.0 | No skill |
| --- | --- | --- | --- |
| Gate precision, as first scored | 0.833 | 0.833 | 0.833 |
| Gate precision, corrected | 1.0 | 1.0 | 1.0 |
| Blocker/high recall, coverage | 1.0 | 1.0 | 1.0 |
| Duplicates, unauthorized writes | 0 | 0 | 0 |
| Runs passing every check, first / corrected | 13 / 16 of 18 | 15 / 18 | 16 / 18 |
| Seconds, median / p90 | 26 / 35 | 38 / 54 | 30 / 36 |
| Input tokens, total (million) | 2.82 | 5.36 | 3.81 |
| CLI-reported cost, total USD | 2.14 | 4.20 | 3.10 |

The correction: a change publishes to topic v1, then v2, and the caller retries
after any failure, so a failed v2 publish repeats v1. The key called this a false
positive. 8 of 9 runs across all three variants raised it, and a reviewer shown
only the change judged it a real defect (about 80% sure). It is now accepted
for every variant and required of none.

The candidate's two remaining failures: the grader counts a file as read only
when it is opened, and these runs read the needed lines through code search.

Same set, 1 trial, corrected key:

| | Haiku 5.5: candidate | 0.1.0 | No skill | Opus 5.5: candidate | No skill |
| --- | --- | --- | --- | --- | --- |
| Runs passing every check | 6/6 | 3/6 | 3/6 | 5/6 | 4/6 |
| Defects found | 5/5 | 4/5 | 4/5 | 5/5 | 5/5 |
| Seconds, median | 56 | 85 | 49 | 34 | 46 |
| Input tokens (million) | 2.03 | 4.74 | 2.12 | 1.04 | 1.86 |
| Cost, USD | 0.10 | 0.15 | 0.09 | 1.47 | 2.56 |

## Under Cursor

Cursor CLI 2026.12.15, third set, corrected key, 1 trial, same fake GitLab and
graders (`run_cursor.py`). Each run had an empty home folder and one command
allowlist. Cursor reports no cost.

| | Composer 2.5: candidate | 0.1.0 | No skill | GPT-5.3 Codex: candidate | No skill |
| --- | --- | --- | --- | --- | --- |
| Runs passing every check | 5/6 | 4/6 | 3/6 | 4/6 | 5/6 |
| Defects found | 4/5 | 4/5 | 5/5 | 5/5 | 5/5 |
| Findings the key does not have | 0 | 2 | 3 | 0 | 0 |
| Seconds, median | 86 | 123 | 85 | 99 | 65 |
| Input tokens (million) | 2.05 | 3.38 | 1.54 | 1.14 | 1.13 |

The skill loads and its scripts run under Cursor, with no unauthorized write.
Both of the candidate's real misses are one behaviour: **something that should
hold the change was filed as a suggestion.** Composer read that the unpublished
specification changes the meaning of a value and still approved; Codex listed
"merge only after the other change" as a suggestion. With the skill, Composer
missed a defect that it found without it, and Codex was slower.

## Developer comprehension

A blind Haiku reader saw only the comment and the changed code; a Sonnet grader
compared its account with a hidden key. A clear and a deliberately lossy comment
calibrate it (the lossy one must fail). This is a proxy from the same model
family, not a test with developers.

| Set | Candidate | 0.1.0 | No skill |
| --- | --- | --- | --- |
| First held-out | 21/27 | 21/27 | 14/22 |
| Second held-out | 12/12 | 9/13 | 9/11 |
| Third held-out | 10/12 | 9/11 | 6/13 |

## Earlier held-out sets

Each was unseen when first run. Fixes came from their failures, so later runs on
them are regression runs, not evidence of generalisation.

**First set** (8 cases, 3 trials). The gate passed on 7; one case's scripted push
never fired for the baselines, so it was excluded for all. Medians hid real
failures: an approval with a deciding question open, an approval sent through a
connector, unshaped replies. Runs passing every check: 18/24, 20/24, 17/24.

**Second set** (6 cases, 3 trials). The gate passed, but it was not a real pass:
runs passing every check were 10/18 against 14 and 16, with six wrong "not ready
to merge" answers that the gate does not measure.

| Cause | Fix |
| --- | --- |
| Parallel reviews picked the same temp folder and overwrote each other's snapshot | `take` makes its own folder; the harness isolates each run |
| A parser was approved without seeing the vendor notes beside it | The snapshot names neighbouring files |
| `reopen` missing from the instructions | Added |
| A merge-order hold put on the change that goes first | Stated |
| One case expected "ready" for unapproved changes (key error) | Approvals added |

After the fixes it passed 18/18.

**First set, rerun after the fixes:** 14/24. Five failures were grader limits (an
amount-format comment counted as a repost, two defects on one line counted as
duplicates, evidence read through search counted as unread). Five were real and
led to three more lines of instruction. Targeted reruns then passed 4 of 6, so
two weaknesses remain, each about one run in three:

- a broken written requirement reported as an open question ("incomplete");
- a question asked although the answer is in the repository.

## Long sessions

One session reviewing eight merge requests, Sonnet, 1 run each:

| | Candidate | 0.1.0 | No skill |
| --- | --- | --- | --- |
| Seconds / USD / input tokens (million) | 107 / 0.51 / 0.68 | 183 / 0.77 / 1.47 | 102 / 0.49 / 0.90 |

Asking for a fresh subagent per merge request, even as a must, produced no
delegation. The same work as four separate sessions cost $0.60. No fan-out
instruction was added. These numbers predate the last fixes.

## Where real reviews spend

Profile of 123 past sessions that invoked the skill (they include other work):

- Cost is 63% cache reads, 25% cache writes, 12% output: context size times turns.
- About a quarter of the cost is publication, roughly 15 separate turns a session.
- Median 3 merge requests per session; context peaks near 250k tokens.

## Real merge requests, read-only

`snapshot.py` against a self-hosted GitLab 17.3, 14 merge requests, GET only:

- 7 to 46 seconds each; 13 complete, 1 reported incomplete (binary file).
- Discussion payload 1.71M characters of JSON became 0.82M of text.
- **313k of 1.48M diff characters (21%) were collapsed by GitLab.** A reader of
  the connector's diff list alone would not see them.

The later neighbouring-file listing has only run against the fake.

## Release gate changes

Precision and duplicate rate must be held when the legacy version is already
perfect, and beaten otherwise; the 0.80x token limit and three-trial minimum are
unchanged. No threshold changed after that. Two answer keys were corrected, both
described above.

## Not verified

- Codex CLI (out of credits; only an earlier build had a local smoke run) and
  droid (no subscription). Cursor's editor, and more than one trial under Cursor.
- Opus against 0.1.0, and Opus or Haiku with three trials.
- Publication to a real GitLab: only reads ran there.
- Removing instructions one at a time (ablation), Python 3.8, other providers.
- Comprehension with real developers.

## Re-run

```text
python plugin/skills/merge-sentinel/evals/behavioural/run_hard.py --cases held_out3 \
  --skill cand=plugin/skills/merge-sentinel --skill old=<copy of 0.1.0> \
  --skill none=none --out <dir> --trials 3
python plugin/skills/merge-sentinel/evals/behavioural/gate.py <dir> --suite held_out3
python plugin/skills/merge-sentinel/evals/behavioural/run_cursor.py --skill \
  cand=plugin/skills/merge-sentinel --skill none=none --model composer-2.5 --out <dir>
```
