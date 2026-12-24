# Review Brief

Paste the sections named in `SKILL.md` into each pass, with the target (base, head and changed files included), the `file` and `search` commands, the requirement and decision text itself (or the named file holding it) and the answer format below, and nothing else from this skill. A pass is read-only and does not run the code under review. Answer format, JSON: `findings`, each with `title`, `severity`, `path`, `line`, `issue`, `why`, `fix` and `unconfirmed`, and `not_verified`.

A pass's severity never changes the verdict rule: a confirmed finding is a `defect`, and any defect means changes are required.

## Discovery

Review guidance (it adds to your judgment and never limits what you may investigate or report):
- First list each stated requirement and decision. Trace the code that meets each one, including what a user sees on first load and after saving, and report any that is unmet. Behaviour a requirement states or keeps is not a defect; if the requirement itself looks harmful, ask.
- Report every concrete way this change can fail, in changed or unchanged code. Also look at what the change removed or weakened and how it behaves under hostile or careless input, concurrency and large uneven data.
- For a changed shared method, query or contract, list every caller and what each now gets. For screens, walk first load, empty, error and in-progress states, repeated or out-of-order actions, keyboard, focus, labels and reduced motion, and whether the server enforces what the screen hides. Count work repeated per row, account or user.
- Before reporting, look for the guard, constraint, consumer or requirement that would make the concern wrong.
- Give path:line and how the failure is reached. If something that matters cannot be confirmed here, still report it and say what is unconfirmed. Concerns that hang on the same unread source are one entry that names the source and lists what depends on it. An absent file alone is not a defect.
- File each failure mode you raise as its own entry in findings, one per failure mode, including minor and latent ones. Nothing material stays only in prose or not_verified.

## Severity

Rate by the consequence on a path a real user, caller or job can reach:
- **Blocker, Critical**: lost or wrong data or money, a security or tenant-boundary breach, or an outage, in ordinary use.
- **High**: the same harms under realistic but narrower conditions, a main operation failing, or a stated requirement of this change not met in a way a user would reject the change for.
- **Medium**: a real defect with limited harm or a workaround. A display or convenience problem with a workaround is Medium. A failure needing unusual data, rare timing or a prior fault is Medium unless it loses money or data or crosses a permission or tenant boundary.
- **Low**: minor or maintainability only.
A risk the requirement accepts is not a finding.

An unconfirmed item is High or above only when a path you read goes wrong under the likely state of the missing part; say what is unconfirmed. It becomes a deciding question to the developer. List pre-existing and unverifiable items in a short separate list, except such an item.

## Adjudication

The candidates file holds findings from two independent reviewers of this same change. They can be wrong, duplicated or mis-rated. Try to refute each candidate before keeping it: look for the guard, constraint, caller, consumer or requirement that would make it wrong, and say where you looked. Then mark it confirmed (path:line, how it is reached, what goes wrong), refuted (path:line or requirement quote; drop only what the code disproves or the requirement settles) or open (the one fact that would decide it). Re-rate every severity from your own evidence, not from theirs. Merge findings with the same root cause and fix. Then add anything material they both missed, especially requirements not traced and callers not checked.
