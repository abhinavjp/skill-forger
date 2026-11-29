# Decision frontier

Build it from the current task only: request or issue evidence, approved
artifacts, repository evidence, selected knowledge, and `decisions.md`. Keep each
item's source and freshness rather than copying raw payloads, and do not turn
this into broad Discovery.

Sort every candidate:

- **Answered or settled:** reuse and cite it. Reopen only for evidenced
  contradiction, staleness, or material scope change.
- **Evidence can answer it:** retrieve and reconcile that evidence first.
- **Waiting for a prototype:** held by an owed prototype (shared contract),
  marked "prototype first", or dependent on one that is. Name it as waiting for
  forge-prototype, without a suggested answer.
- **Ready:** ask the accountable human.
- **Dependent:** ask after its prerequisite is settled.

Preference and policy are the user's to decide, so do not assume them. A technical
choice that changes no behaviour, data, permission, cost, or reversibility is not
a question for them.

Return the grouped round, the recorded answer, or "no unresolved human
decisions", then stop. The one exception: after recording a candidate that
forge-prototype handed over, return to the prototype session.

## Prototype candidates (`P-###`)

A candidate is handed over by forge-prototype with its alternatives and ledger
locator, or is a `P-###` in `prototype-decisions.md` that no `decisions.md`
record cites. Record it only when the user names the chosen option, or drops the
question, in their own words; general praise such as "looks good" does neither,
so ask. The record must stand alone, because the ledger is non-binding:

- the user's own words;
- `Behaviour:` one line stating the chosen behaviour, or
  `none (question dropped)`;
- the evidence, carrying the reason for any check that was only `UNMEASURED`;
- `Source:` every `P-###` for this question (an entry and those it replaces),
  comma-separated on one line; a pointer only.

Add no other ids or statuses.
