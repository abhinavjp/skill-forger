# Review Patterns

## Adversarial posture

For each material change, state what it claims. Competing hypothesis: a specific input, state transition, caller path, permission boundary, failure path, concurrency schedule, data shape or requirement mismatch that would make the claim wrong. Test it against the code, then look for the strongest counterevidence: guards, contracts, tests, transaction boundaries, local policy, unchanged paired behaviour.

Keep it only if a concrete failure scenario survives; otherwise it is disproven, or blocked when the smallest evidence needed cannot be obtained. Suspicion and missing context are not defects. Later counterevidence withdraws the finding: say so.

## Lenses

Use the ones the change activates.

- **Scope**: failures the change causes, or was meant to stop and does not, wherever the failing line is. Other pre-existing concerns are out-of-scope observations.
- **Contracts**: caller and callee contracts, state transitions, returned values, null and error paths, partial success, retry, persistence, API boundaries, tests.
- **Boundaries**: tenant or authorization boundary, secrets and personal data, permission checks, disabled-feature paths. For security, name the asset, trust boundary, attacker capability, abuse path, existing control and residual impact.
- **Pairs**: paired actions, interface and implementation, request and response, migration and runtime, UI and API, parity between clients.
- **Removed**: what a deleted or renamed line used to guarantee, and who still relies on it.
- **Requirements**: only against an authoritative source; its absence is an evidence status, not a defect.
- **Limits**: new calls' default output, page and length limits against real data sizes, not test data.
- **Performance**: only with operative evidence: query or I/O multiplicity, unbounded work, locking, payload growth. Judge at the production size the project states, not the test data's.

## Fix feasibility

A wrong fix costs more than a missing one. Search for other users of anything the fix would change; check old clients, stored data and deploy order; follow the nearest local pattern. Name what it must not break. If that is outside what you can read, give the direction and what the author must confirm.

## Comment quality

Write findings in the shape in `SKILL.md`. Where a test or reproduction would settle it, name it in the fix. Severity and confidence are independent: publish proven and strong defects, keep plausible ones as questions. No praise or unrelated refactors.
