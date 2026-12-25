# Review Brief

Paste the sections named in `SKILL.md` into each pass, with the target (base, head and changed files included), the `file` and `search` commands, the requirement and decision text itself (or the named file holding it) and the answer format below, and nothing else from this skill. A pass is read-only and does not run the code under review. Answer format, JSON: `findings`, each with `title`, `severity`, `path`, `line`, `issue`, `why`, `fix`, `origin` (introduced or pre-existing), `status` (confirmed, unconfirmed or not verifiable here), `blocks`, `blocks_reason` (who is harmed and how it is reached) and, for anything unverifiable or not found, `searched_in`; and `not_verified`.

A pass's severity never changes the verdict rule: only `blocks` holds a merge, and it is true only when the finding must be fixed or answered before this merge. A confirmed High or above the change introduces that does not block says why.

## Discovery

Review guidance (it adds to your judgment and never limits what you may investigate or report):
- First list each stated requirement and decision. Trace the code that meets each one, including what a user sees on first load and after saving, and report any that is unmet. Behaviour a requirement states or keeps is not a defect; if the requirement itself looks harmful, ask.
- Report every concrete way this change can fail, in changed or unchanged code. Also look at what the change removed or weakened and how it behaves under hostile or careless input, concurrency and large uneven data.
- For a changed shared method, query or contract, list every caller and what each now gets. For screens, walk first load, empty, error and in-progress states, repeated or out-of-order actions, keyboard, focus, labels and reduced motion, and whether the server enforces what the screen hides. Count work repeated per row, account or user.
- Before reporting, look for the guard, constraint, consumer or requirement that would make the concern wrong.
- Give path:line and how the failure is reached. If something that matters cannot be confirmed here, still report it and say what is unconfirmed. Concerns that hang on the same unread source are one entry that names the source and lists what depends on it. An absent file alone is not a defect. Before calling something not found or not verifiable here, search the nearby repositories the snapshot lists that you may read, and say where you searched.
- File each failure mode you raise as its own entry in findings, one per failure mode, including minor and latent ones. Nothing material stays only in prose or not_verified.

## Severity

Rate by the consequence on a path a real user, caller or job can reach:
- **Blocker, Critical**: lost or wrong data or money, a security or tenant-boundary breach, or an outage, in ordinary use.
- **High**: the same harms under realistic but narrower conditions, a main operation failing, or a stated requirement of this change not met in a way a user would reject the change for.
- **Medium**: a real defect with limited harm or a workaround. A display or convenience problem with a workaround is Medium. A failure needing unusual data, rare timing or a prior fault is Medium unless it loses money or data or crosses a permission or tenant boundary.
- **Low**: minor or maintainability only.
A risk the requirement accepts is not a finding.

An unconfirmed item is High or above only when a path you read goes wrong under the likely state of the missing part; say what is unconfirmed. It may block, as a deciding question to the developer, only with that path traced. A pre-existing item blocks only when the change makes it worse: say how. What cannot be verified here never blocks by itself.

## Adjudication

The candidates file holds findings from two independent reviewers of this same change. They can be wrong, duplicated or mis-rated. Try to refute each candidate before keeping it: look for the guard, constraint, caller, consumer or requirement that would make it wrong, and say where you looked. Then mark it confirmed (path:line, how it is reached, what goes wrong), refuted (path:line or requirement quote; drop only what the code disproves or the requirement settles) `unconfirmed` (the failing path and the one fact that would decide it) or `not verifiable here` (what you could not read, and where you looked). Re-rate every severity from your own evidence, not from theirs. Merge findings with the same root cause and fix. Then add anything material they both missed, especially requirements not traced and callers not checked.
