# Merge Sentinel 0.2.0: separated verdicts, scoped authority, less work

## Evidence

Aggregates from 123 past sessions on one machine that invoked the skill. They
include some non-review work, so read them as the shape of the cost, not the
cost of one review. No session content is reproduced here.

| Measure | Median or total |
| --- | --- |
| Model turns per session | 53 (median) |
| Active time | 21 minutes (median) |
| Context re-sent per turn | about 176k tokens (median) |
| Tool calls per model turn | 1.32 |
| Largest tool results, by total size | discussions, git output, issue tracker, file contents, diffs |
| Sessions that ran the skill's own scripts | 10 of 123 |
| Delegated work, share of output tokens | 13% |

Cost is turns times context. The levers are fewer round trips, smaller
always-loaded instructions and not fetching the same thing twice. Lease and
queue machinery that the skill required was mostly not used.

Recurring failures seen in the same history: a resolvable thread opened for a
merge-order note, a proposed fix that broke a repository convention, a claim
that something was missing that came from a design note rather than the code,
a duplicate thread after a failed write, summaries left stale by later rounds,
and threads anchored to the wrong line.

## Decisions

- Four results instead of one verdict: code verdict, merge eligibility,
  delivery eligibility, advisory. A hold names basis, scope and clearing action.
- Authority is a grant (repository, merge requests, operations, optional
  revision) stored in the ledger. The older `authority == operation` form still
  works when a ledger has no grants.
- Depth follows risk. A light review loads `SKILL.md` only.
- The expansion-lease queue stays for compatibility and is no longer required.
- Project rules live in a policy file read from the target branch. A policy can
  add gates, never grant writes.
- Validators gained: grants, batch validation, outcome recording, duplicate
  skip, expiring locks, issued fingerprints, dependency-based evidence reuse.

## Guidance used

- Soften forceful wording and give reasons; prefer outcomes to fixed steps:
  [prompting best practices](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices).
- Keep `SKILL.md` small, references one level deep and loaded on a condition:
  [skill best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices),
  [Agent Skills specification](https://agentskills.io/specification).
- Do not add verification passes that repeat what a strong model already does:
  [Claude Opus 5 prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5).
- Cursor's current guidance could not be read, so Cursor behaviour is untested.

## Measurement

`plugin/skills/merge-sentinel/evals/behavioural/` runs 17 scenarios against any
copy of the skill with a mock provider that logs every write. Results are in
[RESULTS.md](../testing/merge-sentinel/RESULTS.md).

## Second round: move the work into scripts

The first round's numbers did not justify the change, so real sessions were
profiled: cost is context size times turns, not wording. `snapshot.py` collects
everything once, `publish.py` posts a round in one command, and the text shrank
around them. An independent review of the two scripts found 13 defects, all
fixed with tests. Measurements and limits: `../testing/merge-sentinel/RESULTS.md`.

## Third round: plain findings and held-out sets

- Findings have one shape (title, Issue, Why, Fix), rendered by `publish.py`
  from fields, so format does not depend on the model remembering it.
- Evidence the model kept missing is collected by the script instead of asked
  for in prose: uses of changed names, then neighbouring files.
- State that two reviews can share is created by the script, never named by
  the model.
- Three held-out sets were used one after another; each stopped counting as
  unseen once a fix came from it.
