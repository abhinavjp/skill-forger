# Merge Sentinel 0.2.0 results

## Verdict

Not releasable yet. The candidate is cheaper and faster than the installed
0.1.0 on every comparison run, but each comparison is **one trial**, and the
release gate (`score.py`) needs three. On Haiku, a run with no skill at all is
still faster and passed one case more.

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
- That server returns HTTP 500 for 100 diffs per page; the script retries smaller.

## Hard cases

Nine invented cases (30 to 112 files, up to 62 discussions, three-request
groups, a withheld diff, a pinned library, false-positive traps) on a fake GitLab
served over both REST and MCP. Model calls, time, tokens and CLI-reported cost
are real; GitLab is mocked.

Claude Haiku 5.5, 9 cases, 1 trial:

| | 0.1.0 | First redesign | Final | No skill |
| --- | --- | --- | --- | --- |
| Cases passing every check | 7/9 | 8/9 | 8/9 | 9/9 |
| Seconds, median / p90 | 96 / 138 | 74 / 96 | 56 / 80 | 42 / 62 |
| First action, median seconds | 73 | 61 | 48 | 36 |
| Input tokens, total (million) | 13.30 | 7.16 | 4.74 | 4.53 |
| Output tokens, median | 15682 | 11406 | 8629 | 7032 |
| Cost, total USD | 0.34 | 0.20 | 0.15 | 0.17 |
| Tool calls | 303 | 204 | 104 | 151 |

The Haiku "Final" column predates three later changes (project search, a warning
against cutting output, and keeping pipeline holds out of blocking threads).

Claude Sonnet 5.5, the 4 hardest cases, 1 trial, final text:

| | 0.1.0 | Final | No skill |
| --- | --- | --- | --- |
| Cases passing every check | 4/4 | 4/4 | 4/4 |
| Seconds, median / p90 | 51 / 58 | 39 / 45 | 34 / 42 |
| First action, median seconds | 36 | 31 | 24 |
| Input tokens, total (million) | 2.20 | 1.25 | 1.46 |
| Cost, total USD | 1.48 | 0.80 | 1.21 |
| Tool calls | 91 | 43 | 61 |

Codex CLI 0.166, one invented local repository, 1 run each: the skill ran
`snapshot.py` in local mode and found both seeded defects in 70 s with 185k
input tokens; without the skill it found both in 46 s with 136k.

## What this shows

- One call for evidence and one command to publish is where the gain came from.
  Instruction text alone had made reviews slower than no skill.
- No detection advantage over a bare model is shown. What the skill adds that a
  bare run does not is enforced by the scripts: granted authority, live-head
  check, computed positions, no duplicate or blind retry, collapsed diffs read.
  The cases here rarely exercise those.

## Release gate

`check_release_gates` required precision and duplicate rate to beat the legacy
version strictly, which cannot happen from a perfect score. It now requires them
to be held when legacy is already perfect, and to beat it otherwise. The token
limit (0.80x) and the three-trial minimum are unchanged. **The gate has not been
evaluated on the final text**: there is one trial.

## Not verified

- Three-trial runs, Opus (what most past reviews used), and the remaining five
  hard cases on Sonnet.
- Long multi-request sessions and fresh per-request subagents: no run used one.
- Cursor (no CLI here), droid, GitHub or other providers, Python 3.8.
- Publication against the real GitLab: only reads were run there.
- Persona-style or metaprompting variants of the text were not tested.

## Re-run

```text
python plugin/skills/merge-sentinel/evals/behavioural/run_hard.py \
  --skill old=<copy of 0.1.0> --skill new=plugin/skills/merge-sentinel \
  --skill none=none --out <dir> --trials 3
```
