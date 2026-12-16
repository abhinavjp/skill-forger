# Merge Sentinel 0.2.0 against 0.1.0

Measured 2026-12-16 with `evals/behavioural/run_behavioural.py`, Claude Code
2.1.292, `claude-sonnet-5-5`, mock provider, no connectors.

## Verdict

**This candidate does not pass the repository's release gate**
(`score.py` `check_release_gates`): it wants 3 runs per version, input tokens at
most 0.80x the old version, better precision and fewer duplicates. Measured: 1
to 2 runs, about 0.83x, precision no better (one new false defect), and no
duplicates on either side to improve on. The order-of-magnitude efficiency
target is not met.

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

An earlier 45-run baseline of 0.1.0 alone failed to post on an authorized
follow-up in 2 of 3 trials. In one it lost the authority ("this request did not
say I may post"), which is the reported failure. In the other the eval sandbox
blocked its validator. In the single matched pair here both versions passed.

The miss above led to a wording change in `project-policy.md` after the run.

`ordering-hold` states in its description that the change is fine on its own,
and it does not reproduce a group hold across several merge requests.

## Size of the text

It is larger, not smaller. Bytes loaded, if every listed file is read:

| Path | 0.1.0 | 0.2.0 |
| --- | --- | --- |
| Light review | 9739 (`SKILL.md` and review patterns) | 5724 (`SKILL.md`) |
| Standard review | 9739 | 9900 |
| Publishing | 12434 | 16086 |
| All references | 13850 | 17902 |
| Runtime Python | 19523 | 30398 |

The reference and script growth is the new authority, policy and ledger
behaviour. Only the light path is smaller.

## Not delivered

- A deterministic snapshot step that fetches and compacts connector data. Past
  sessions point to large connector responses and long sessions as the main
  cost, so this is where a large saving would have to come from.
- A per-merge-request fresh context.

## Not verified

- Python 3.8: `uv` is not installed here; only a grammar parse ran.

## Unmeasured

- The final 0.2.0 text and validators.
- Large real merge requests, delegation overhead (delegation was disabled),
  allowance consumption beyond the CLI's cost figure.
- Any other model, including a smaller one, and any other host (Codex, Cursor,
  droid).
- Trigger routing: the description did not change.

## Re-run

```text
python plugin/skills/merge-sentinel/evals/behavioural/run_behavioural.py \
  --skill old=<copy of 0.1.0> --skill new=plugin/skills/merge-sentinel \
  --out <dir> --trials 3
```
