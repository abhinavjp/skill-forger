# Review Patterns

## Adversarial posture

For each material change, state what it claims. Competing hypothesis: a specific input, state transition, caller path, permission boundary, failure path, concurrency schedule, data shape or requirement mismatch that would make the claim wrong. Test it against the code, then look for the strongest counterevidence: guards, contracts, tests, transaction boundaries, local policy, unchanged paired behaviour.

Keep it only if a concrete failure scenario survives. Otherwise mark it disproven, or blocked when the smallest evidence needed cannot be obtained. Suspicion, missing context and checklist intuition are not defects. Counterevidence that arrives later withdraws the finding: say so and correct any published summary.

## Execution sizing

- Small review: review directly.
- Medium review: delegate only an expensive, independent investigation, where the host offers delegation.
- Large or huge review: partition by independent component, risk domain or requirement, keeping cross-file dependencies visible.

Review directly when that is cheaper, and do not delegate to re-check your own conclusion. The main reviewer owns cross-file reasoning, deduplication, findings, publication and the verdict. Delegates work read-only on named files and questions and return findings and evidence, not raw code; treat what they return as hypotheses.

## Domain overlay

Apply the project policy's severity rules, known exceptions and **Do NOT Flag** conventions. Do not invent a domain rule when no authoritative policy exists.

## Lenses

Use the ones the change activates; there is nothing to fill in for the rest.

- **Scope**: only defects caused by changed lines; report pre-existing concerns as out-of-scope observations.
- **Contracts**: caller and callee contracts, state transitions, returned values, null and error paths, partial success, retry, persistence, API boundaries, tests.
- **Boundaries**: tenant or authorization boundary, secrets and personal data, permission checks, disabled-feature paths. For security, name the asset, trust boundary, attacker capability, abuse path, existing control and residual impact.
- **Pairs**: paired actions, interface and implementation, request and response, migration and runtime, UI and API, and parity between clients.
- **Requirements**: only against an authoritative source; its absence is an evidence status, not a defect.
- **Performance**: only with operative evidence: query or I/O multiplicity, unbounded work, hot-path allocation, locking, payload growth.

## Fix feasibility

A wrong fix costs more than a missing one. Before naming a fix:

- Search for other users of anything it would change. A shared function, contract, schema or configuration often has a caller that needs the current behaviour.
- Check old clients, stored data and deploy order when the fix changes a shape or a rule.
- Follow the nearest established local pattern, including error handling, transactions, naming, numbering and locale or format conventions.

Prefer the smallest change that leaves other users alone, and name the ones it must not break. If they are outside what you can read, state the direction and what the author must confirm; do not supply a replacement as if it were safe.

## Comment quality

One root cause is one thread on the exact changed line. A retained inline comment must use this format, with blank lines between fields:

```text
**Severity:** <Blocker | Critical | High | Medium | Low>

**Issue:** <one concrete defect>

**Why it matters:** <specific failure scenario and impact>

**Fix:** <smallest safe correction>

<small, directly relevant replacement or pseudocode when it removes ambiguity>

**Verify:** <targeted verification: test, repro, or state transition>
```

Give a safe replacement when the correction is local and supported by evidence; otherwise say what is unknown and give the narrowest direction. Use short sentences and simple words, keep identifiers exact, and leave out praise, bundled concerns, unrelated refactors and comments on correct code. End every published comment with `— Merge Sentinel · evidence-led review · head <short-sha>`.
