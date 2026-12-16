# GitLab Transport

## Capability matrix

Resolve once per run, from the tools that actually exist, and reuse it: which layer (MCP, API, browser, or a project CLI) serves each of `read-metadata`, `read-diff`, `read-file`, `read-discussions`, `top-level-note`, `reply`, `inline-discussion`, `resolve`, `reopen`, `approve`. Do not assume a layer offers an operation. Probe again only after an authentication, permission or transport failure.

## Acquisition

Before code review, read MR metadata and description, all notes and all discussion pages, with developer replies and resolved and updated state. This one snapshot serves deduplication, re-review and thread gating. If pagination or permissions prevent completeness, mark discussion coverage partial and do not claim all threads are clear.

Load supplied or discoverable issue and specification context before code, through the implementation-compliance reference. This Skill adds no issue-tracker writes.

## Operation routing

Use the first layer that offers the operation, then the next on failure. An MCP inline draft is not a published discussion; never silently downgrade a published-discussion request into a draft.

## Freshness

Re-fetch head, diff version and discussions once, immediately before the first write, or before the final verdict when nothing is written and time has passed or the user says something changed. A head-checked write that the provider rejects as stale restarts from the delta.

## Publication ledger

Record every publication attempt and its verification state in the ledger (`publication.md`).

## Verification

A response returning the created object verifies it; confirm the round with one discussions read. An errored write is uncertain until read back.
