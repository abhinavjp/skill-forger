# Publication

## Failures and uncertainty

`publish.py` reports each operation. `failed` did not happen: fix the cause and run the same command again. `UNCERTAIN` may have happened: run the same command again; it reads the remote first and sends only what is absent. `skipped` is already there. A stale head, or a policy edited or unreadable since the snapshot, stops every write: snapshot again and review what moved. Head, target and policy are re-read before every write, so a change mid-batch stops the rest; one landing between that read and the write cannot be stopped. `approve` waits while this reviewer's own threads are open. Report what was and was not published.

## Writing through a connector

Merges, issue updates and messages follow project policy and the user's authority. Read the head again, merge with the source-SHA guard, then read back. List every merge request of the issue and its comments first: merge a grouped set together, or say which waits and why. Send one message per recipient per issue.

Use this only where the scripts cannot reach the provider. Re-read head and discussions once, immediately before writing; drop or `reply` to anything already raised. Validate the round in one call with `validate_publication.py validate`, send the writes together, then `record` their outcomes in one call:

```json
{"schema_version": 1, "target": {"repository": "group/app", "merge_request": "12"},
 "snapshot": {"head_sha": "…", "diff_version": "…"},
 "remote": {"head_sha": "…", "diff_version": "…", "mergeability": "mergeable"},
 "operations": [{"operation_id": "f1", "idempotency_key": "12:f1", "operation": "top-level-note", "body": "…"}]}
```

A connector cannot approve: `validate` refuses `approve`, because it sees what you typed, not the computed gates and evidence. Only `publish.py` approves. Each note, reply and inline discussion needs its `body`, the exact text to be sent, so a quick action in it is refused. An `inline-discussion` needs `position` (`base_sha`, `start_sha`, `head_sha`, `path`, `new_line`, `commentable`). `record` takes `{"schema_version": 1, "results": [{"idempotency_key": "12:f1", "state": "confirmed", "remote_object_id": "…"}]}`, and `failed` for anything reserved but not sent. A write that errored or timed out is `uncertain`: read the remote before recording or retrying. An inline draft is not a published discussion.

Where no script runs at all, apply the same checks by hand and say so.
