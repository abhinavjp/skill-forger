# Review Brief

Paste the sections named in `SKILL.md` into each pass, with the target, the `file` and `search` commands and the requirements, and nothing else from this skill. Ask for JSON: `findings`, each with `title`, `severity`, `blocks_merge`, `path`, `line`, `issue`, `why`, `fix` and `unconfirmed`, and `not_verified`.

`blocks_merge` is a pass's field, never an item's. When you write the items:
- Confirmed, Blocker to High: a `defect`; leave `blocks` out, whatever `blocks_merge` says.
- Confirmed, Medium or Low: `blocks_merge` false becomes `"blocks": false` with `"not_blocking_because"`; true means leave `blocks` out.
- Unconfirmed: a `question`, as `SKILL.md` says.

## Discovery

Review guidance (it adds to your judgment and never limits what you may investigate or report):
- Report every concrete way this change can fail, in changed or unchanged code, and every stated requirement it misses.
- Also look at what the change removed or weakened, what else relies on what it changed, and how it behaves under hostile or careless input, concurrency and large uneven data.
- Give path:line and how the failure is reached. If something that matters cannot be confirmed here, still report it and say what is unconfirmed.
- File every concern you raise as its own entry in findings, one per failure mode, including minor, latent and unconfirmed ones and old paths this change makes behave differently. Severity and blocks_merge carry the doubt; nothing material stays only in prose or not_verified.

## Severity

Rate by consequence and reachability:
- **Blocker, Critical, High** block. Merging causes, on a path a real user, caller or job can reach: wrong or lost data or money, a security or tenant-boundary exposure, an outage or failed main operation, or a stated requirement of this change not met. Use Blocker or Critical for the worst of these.
- **Medium, Low** do not block: real but limited defects (a workaround exists, conditions are rare, or only maintainability suffers). They block only when a mandatory gate or explicit owner direction says so.

An unconfirmed item that would be High or above if true keeps that severity and says what is unconfirmed. It becomes a deciding question to the developer; do not lower it to Medium or Low. List pre-existing and unverifiable items in a short separate list, except such an item.

## Adjudication

The candidates file holds findings from two independent reviewers of this same change. They can be wrong, duplicated or mis-rated. Check each against the code: keep what you confirm; keep what you can neither confirm nor disprove with blocks_merge false and say what is unconfirmed; drop only what the code disproves (name the path:line), merge only findings with the same root cause and fix, and set severity and blocks_merge from the evidence. Add anything material they both missed.
