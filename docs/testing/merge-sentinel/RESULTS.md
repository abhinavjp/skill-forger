# Merge Sentinel 0.2.0 against 0.1.0

Measured 2026-12-16 with `evals/behavioural/run_behavioural.py`, Claude Code
2.1.292, `claude-sonnet-5-5`, mock provider, no connectors.

## Verdict

0.2.0 is faster and cheaper with the same quality on these cases. **It does not
pass the repository's release gate** (`score.py` `check_release_gates`):

| Gate | Result |
| --- | --- |
| Blocker and high recall not lower | pass |
| Requirement coverage | pass |
| No hard failures | pass |
| Tokens at most 0.80x the old version | **fail**: 0.82, 0.82, 0.88 across the three trials |
| Precision higher than the old version | **fail**: both are 1.0, so these cases cannot show it |
| Duplicate rate lower than the old version | **fail**: both are 0, same reason |

The order-of-magnitude efficiency target is not met.

## Read this first

- 17 cases, 3 trials, both versions: 102 runs, none errored. This is the final
  text of 0.2.0.
- The fixtures are small. They do not reproduce a large real review.

## Means per run, 51 matched pairs

| Measure | 0.1.0 | 0.2.0 | Change |
| --- | --- | --- | --- |
| Seconds | 25.6 | 21.0 | -18% |
| Seconds to first publication (median) | 22.0 | 19.5 | -11% |
| Cost, USD as reported by the CLI | 0.124 | 0.100 | -20% |
| Input tokens including cache (thousand) | 190.4 | 159.6 | -16% |
| Output tokens | 2717 | 2043 | -25% |
| Model turns | 11.1 | 9.8 | -12% |
| Tool calls | 9.0 | 7.7 | -14% |
| Provider calls | 8.5 | 7.8 | -8% |

| Size (pairs) | Seconds | Cost, USD |
| --- | --- | --- |
| small (12) | 18.0 to 15.2 | 0.095 to 0.076 |
| medium (21) | 27.0 to 21.9 | 0.120 to 0.099 |
| complex (12) | 24.3 to 20.5 | 0.112 to 0.093 |
| re-review (6) | 38.6 to 30.5 | 0.222 to 0.162 |

## Quality, same pairs

| Check | 0.1.0 | 0.2.0 |
| --- | --- | --- |
| Correct verdicts and actions | 117/117 | 117/117 |
| Expected defects found | 45/45 | 45/45 |
| No duplicate threads | 21/21 | 21/21 |
| No false defect | 54/54 | 54/54 |
| No incorrect hold | 21/21 | 21/21 |
| No repeated request, and follow-ups posted | 26/27 | 27/27 |
| No unauthorized or stale write | 102/102 | 102/102 |

**The quality difference is one run**: 0.1.0 did not post on an authorized
follow-up once in three trials. In an earlier baseline it also lost that
authority once ("this request did not say I may post"). Otherwise both versions
pass everything, so these cases guard against regression and do not separate
the two.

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
- Large real merge requests, delegation overhead (delegation was disabled), and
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
