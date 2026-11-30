# Discovery impact coverage

Check the dimensions that could matter to this change and skip the rest:

- actors and roles: who can see or invoke it, ownership, who is excluded;
- states and transitions: lifecycle, authentication, entitlement, failure, retry;
- paths and cohorts: channels, regions, migration states, parallel paths;
- permissions and policy: enforced boundaries, data visibility, compliance;
- integrations and contracts: APIs, events, files, dependencies, fallbacks;
- regression and history: earlier failures, reversions, dated requirement changes.

For each that matters, note current behaviour, whether it is affected, where the
evidence is, and what is uncertain. Read comments, attachments, linked work, and
dependencies when they could change an answer. Record anything unavailable and
its effect; being unable to read something is not its absence. Where current
evidence and history conflict, keep both and send the decision to Clarify. Visual
references matter only when they affect the requested visual outcome; note a
relevant missing one as a warning or blocker according to its impact.

## Prototype assessment (UI work only)

Under a `## Prototype assessment` heading below the Goal, record one label from
the list below and its reason. It is not a decision. Non-UI work gets none. Ask: which material uncertainty would a
clickable UI answer better than a written example, screenshot, or acceptance
test?

- Recommended: multi-step journeys, competing layouts or flows, ambiguous state
  transitions, error recovery, cross-role interaction, high-cost rework.
- Optional: limited but consequential UX ambiguity.
- Skip: copy-only tweaks, well-understood minor fixes, backend or security-only
  changes, anything a smaller experiment resolves.
- Cannot determine: say what is missing.

For Recommended, add a `Held for the prototype:` line under the label, then one
`- ` bullet per open decision the prototype is there to answer.

The user may still request a prototype after "skip". No scoring thresholds.
