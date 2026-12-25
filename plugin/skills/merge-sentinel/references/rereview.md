# Re-review

## What moved

Take the snapshot again into the same directory: it prints head movement, changed and new files, and new or updated threads. Skip code re-review only when the head equals the last reviewed head and no prior discussion changed in a way that needs verification; report the standing result and stop. If the earlier head is unknown, do not infer equality.

## What to re-check

Review the delta and whatever earlier conclusions depended on. Do not raise again a finding the owner waived, accepted or deferred, or counterevidence disproved, unless you can quote new evidence; say who and where. If a developer says a thread was agreed, ask the user before reopening it. Keep a conclusion until something it depends on changes; one about callers or about something being absent depends on the head, not only on the files you read. `review_state.py reconcile --state evidence.json --input <dir>/current.json` tracks this.

Validate each claimed fix against current code, not the reply or the resolved flag: did it remove the failure, move it, or create another? A fix is new code: check what it removed and what it newly allows. Search for the same failure by other paths; `fixed` means none is left, otherwise it is `persistent`: say which path is fixed and which is not. Label threads `fixed`, `persistent`, `reopened`, `obsolete` or `new`. A defect in code unchanged since the last round meets the same bar, is labelled missed earlier, and is a `defect` whatever its severity, never an advisory; `blocks` is judged as for any finding.

## Threads

A `resolve` needs `"reason"`, plus `"at"` and `"quote"`: words at the reviewed head that show the failure can no longer happen. A question thread may quote the answering reply at `T3`. A thread whose finding you still list can be resolved only once that item is Medium or Low, is `blocks: false`, is not `not verifiable here`, and gives a `blocks_reason` of four words or more. Give neither if its file is gone. A defect thread that `publish.py` signed never closes on the commit it was raised on; an unsigned one does not record that commit for certain, so check it yourself. On a later commit, if the flagged line is still there, the quoted words must be new since then. A thread that flags no traceable line (removed line, whole file) needs added lines from its own file. Otherwise, and for unsigned threads at the current head, reply and leave the thread open.

The quote check is a guard, not proof that the defect is gone: unrelated new words can pass it. Read the flagged code first, and resolve only when the failure can no longer happen.

When a location cannot be matched with certainty, do not resolve, reopen or reply automatically; report the gap. For a resolved thread that persists and with permission, reopen, then reply.
