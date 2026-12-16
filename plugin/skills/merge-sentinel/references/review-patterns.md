# Review Patterns

## Adversarial posture

For each material change, state what it claims. Competing hypothesis: a specific input, state transition, caller path, permission boundary, failure path, concurrency schedule, data shape or requirement mismatch that would make the claim wrong. Test it against the code, then look for the strongest counterevidence: guards, contracts, tests, transaction boundaries, local policy, unchanged paired behaviour.

Keep it only if a concrete failure scenario survives; otherwise it is disproven, or blocked when the smallest evidence needed cannot be obtained. Suspicion and missing context are not defects. Later counterevidence withdraws the finding: say so.

## Lenses

Use the ones the change activates.

- **Scope**: only defects caused by changed lines; pre-existing concerns are out-of-scope observations.
- **Contracts**: caller and callee contracts, state transitions, returned values, null and error paths, partial success, retry, persistence, API boundaries, tests.
- **Boundaries**: tenant or authorization boundary, secrets and personal data, permission checks, disabled-feature paths. For security, name the asset, trust boundary, attacker capability, abuse path, existing control and residual impact.
- **Pairs**: paired actions, interface and implementation, request and response, migration and runtime, UI and API, parity between clients.
- **Removed**: what a deleted or renamed line used to guarantee, and who still relies on it.
- **Requirements**: only against an authoritative source; its absence is an evidence status, not a defect.
- **Performance**: only with operative evidence: query or I/O multiplicity, unbounded work, locking, payload growth.

## Fix feasibility

A wrong fix costs more than a missing one. Search for other users of anything the fix would change; check old clients, stored data and deploy order; follow the nearest local pattern. Name what it must not break. If that is outside what you can read, give the direction and what the author must confirm.

## Comment quality

Each inline comment, with blank lines between fields: `**Severity:**` (Blocker, Critical, High, Medium, Low), `**Issue:**` one concrete defect, `**Why it matters:**` the failure scenario, `**Fix:**` the smallest safe correction, `**Verify:**` a test or repro. Severity and confidence are independent; publish proven and strong defects, keep plausible ones as questions. Short sentences, exact identifiers, no praise or unrelated refactors.
