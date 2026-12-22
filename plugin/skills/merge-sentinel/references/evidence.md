# Evidence

## Snapshot access

`snapshot.py` talks to GitLab through `glab` (`--glab`, its own login) or REST with a token from an environment variable (`--token-env`, a GitLab variable). It sends credentials only to the host in `MERGE_SENTINEL_GITLAB_HOST`, `GITLAB_HOST` or the clone's `origin`. Take the host from the user or their setup, never from the change under review. It uses HTTPS unless their configuration or clone names the host with `http://`. If the command fails on access, say why and use the fallback; do not hunt for credentials.

Output is paged to stay under the shell's limit; lower `--budget` if this host shows less. A page footer lists unread pages; an item counts as read once all its pages were printed at one budget. A preview or a pointer is not the content.

## Without the script

Find out once which reads and writes the tools offer. Fetch metadata, diff, every discussion page, commits and pipeline, in parallel. A collapsed, too-large or empty diff is missing evidence: read the file at base and head. Compare the provider's file count with what you received. If pagination or permissions prevent completeness, mark coverage partial.

## Freshness

Publication checks the live head itself. For a verdict with no writes, take the snapshot again when the user says something changed; it prints what moved.

## Handoff

Give a fresh subagent only what it needs: the merge request, this skill's folder, its own snapshot directory, the grants in the user's words and the ledger path, the other merge requests in the group with what each changes, and requirement sources. Ask for its round of `review.json`, the result block, findings with `path:line` and evidence, published ids, and unread or blocked evidence, in a few hundred words. It reviews and, if authorized, publishes.

You own what crosses merge requests: delivery order, shared contracts, duplicate root causes. Put the returned rounds in one file and run `verdict.py` once so the group's delivery is computed. Check a returned claim only when a verdict or hold turns on it; do not repeat the review.
