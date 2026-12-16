# Re-review

## Skip decision

Always read current discussions before deciding to skip. Skip code re-review only when the latest reviewed head equals the current head and no prior discussion changed in a way that needs verification (resolved, reopened, or replied to). Then report the standing result from the earlier review and stop: no new pass, no repeat posting. A skip applies only to code analysis; discussion and gate checks still run.

If the reviewed head or prior discussion snapshot is unavailable, do not infer equality: mark the comparison unverified and do the review the verdict needs.

## Snapshot comparison

Review the delta: new commits, changed threads, and whatever earlier conclusions depended on. Keep earlier conclusions until something they depend on changes. A conclusion about callers or about something being absent depends on `head`, not only on the files you happened to read. `review_state.py reconcile --state evidence.json --input deps.json` does this from identifiers (blob SHAs, head, thread update times, policy): `{"schema_version": 1, "current": {…}, "record": [{"key": "…", "conclusion": "…", "depends": ["…"]}]}`.

## Per-finding packet

Validate each fix against current code, not the reply or the resolved flag. `resolve-anchor` and `build-rereview-packet` locate moved code; take automatic thread actions only when the packet says `automatic_actions_allowed=true`.

## Semantic classification

Allowed semantic groups are `fixed`, `persistent`, `reopened`, `obsolete`, and `new`. A defect in code that did not change since the last round is reported and labelled as missed earlier; it meets the same bar, and if low it is advisory.

## Remote discussion action

`ambiguous` or `missing` anchors prohibit resolve, reopen, and reply; produce an evidence-gap entry. When authorized and a resolved discussion remains persistent, reopen first, verify reopened state, then reply.

## Summary groups

Summarize findings by their semantic group.
