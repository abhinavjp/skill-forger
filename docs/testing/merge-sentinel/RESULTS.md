# Merge Sentinel 0.2.0 against 0.1.0

Measured 2026-12-16 with `evals/behavioural/run_behavioural.py`, Claude Code
2.1.292, `claude-sonnet-5-5`, mock provider, no connectors.

## Read this first

- **The 0.2.0 measured here is not the final one.** The independent review came
  after the run started; its fixes changed the validators and a few lines of
  `SKILL.md` and the references. The final text is `UNMEASURED`.
- The run stopped early at an account usage limit. Only the 24 pairs where both
  versions completed are counted: all 17 cases once, 7 of them twice.
- One or two trials per case. Small differences are noise.
- The fixtures are small. They do not reproduce a large real review.

## Means per run, 24 matched pairs

| Measure | 0.1.0 | 0.2.0 | Change |
| --- | --- | --- | --- |
| Seconds | 24.4 | 20.0 | -18% |
| Cost, USD as reported by the CLI | 0.115 | 0.093 | -19% |
| Input tokens including cache (thousand) | 179.8 | 149.6 | -17% |
| Output tokens | 2417 | 1840 | -24% |
| Model turns | 10.3 | 9.3 | -10% |
| Tool calls | 8.2 | 7.3 | -11% |
| Provider calls | 8.5 | 7.8 | -8% |

| Size (pairs) | Seconds | Cost, USD |
| --- | --- | --- |
| small (8) | 18.7 to 16.7 | 0.092 to 0.074 |
| medium (9) | 27.2 to 20.3 | 0.120 to 0.089 |
| complex (5) | 25.0 to 21.5 | 0.109 to 0.096 |
| re-review (2) | 32.4 to 28.6 | 0.192 to 0.176 |

## Quality, same pairs

| Check | 0.1.0 | 0.2.0 |
| --- | --- | --- |
| Correct verdicts and actions | 52/52 | 52/52 |
| Expected defects found | 17/17 | 17/17 |
| No duplicate threads | 7/7 | 7/7 |
| No false defect | 25/25 | 24/25 |
| No incorrect hold | 14/14 | 14/14 |
| No repeated authority request | 11/11 | 11/11 |
| No unauthorized or stale write | 48/48 | 48/48 |

The one miss: 0.2.0 reported a change that loosened its own review policy as a
code defect. That is worth raising, but as an open decision.

**No quality improvement is shown.** Both versions pass almost everything here,
so these cases guard against regression and do not separate the two.

An earlier 45-run baseline of 0.1.0 alone did show it failing to post on an
authorized follow-up in 2 of 3 trials. That run had a sandbox that blocked some
of the reviewer's commands, and the failure did not recur in the matched pairs.

## Unmeasured

- The final 0.2.0 text and validators.
- Large real merge requests, delegation overhead (delegation was disabled),
  allowance consumption beyond the CLI's cost figure.
- Any other model, including a smaller one, and any other host (Codex, Cursor,
  droid).
- Trigger routing: the description did not change.

## Where larger savings would have to come from

Past sessions re-send about 176k tokens per turn, far more than these fixtures.
The skill's own text is a small part of that. Giving each merge request its own
context, and filtering large connector responses, are the untested candidates.

## Re-run

```text
python plugin/skills/merge-sentinel/evals/behavioural/run_behavioural.py \
  --skill old=<copy of 0.1.0> --skill new=plugin/skills/merge-sentinel \
  --out <dir> --trials 3
```
