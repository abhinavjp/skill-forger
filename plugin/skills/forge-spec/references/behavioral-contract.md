# Behavioural Specification contract

`spec.md` records required observable behaviour and binding constraints, not a
plan for building it. The shared
[workflow contract](../../../shared/forge/references/workflow-contract.md) owns
approval, checks, retry, and resume.

## What a reader must find

Choose headings to suit the change; a small change gets a short spec.

- goal, in-scope outcomes, non-goals, and binding upstream constraints;
- the sources used: `context.md`, `decisions.md`, material evidence, selected
  knowledge, external contracts;
- relevant actors, permissions, scenarios, data meanings, and state transitions;
- what changes and what stays unchanged, so a plan cannot quietly broaden it;
- invariants that must keep holding;
- edge, failure, safety, security, non-functional, and external-contract outcomes
  where material;
- requirements, acceptance scenarios, and measurable success conditions;
- traceability: each requirement and scenario to its source.

## Requirement record

For every meaningful requirement:

| Field | Content |
| --- | --- |
| ID | Stable `REQ-###`; keep it while its meaning survives, retire rather than reuse |
| Behaviour | Observable, unambiguous required outcome |
| Scope | Actor, state, input, output, and applicable boundary |
| Verification | Test, inspection, measurement, or acceptance scenario that can prove it |
| Sources | Context evidence, decision, knowledge leaf, or binding constraint |

Split records when separate verification would tell the outcomes apart. Name a
shared rule or contract instead of repeating it.

## Behavioural precision

Describe what an observer receives, which transitions are allowed or prohibited,
and what malformed, absent, duplicate, unauthorized, or failed input does where
material. Include a mechanism only when an upstream source makes it binding, and
say which. Write acceptance scenarios as observable Given/When/Then and success
as a measurable condition. Each scenario traces to a requirement and its source.

## Not-ready outcomes

Return not-ready rather than drafting around a material unresolved choice, an
untestable statement, an unclear preserved-or-changed boundary, or a design
instruction that is not binding. Name the affected source and requirement area
and route it to Discovery or Clarify. Specification neither decides it nor asks
the human directly.
