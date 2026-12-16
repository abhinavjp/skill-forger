# Finding Contract

```text
[Severity] Short imperative title
Invariant: <required behavior>
Failure: <concrete execution scenario>
Evidence: <path:line and causal evidence>
Minimum fix: <smallest safe correction>
Verify: <specific test or observation>
```

Severity and confidence are independent. Severity: `blocker`, `critical`, `high`, `medium`, `low`. Confidence: `proven`, `strong`, `plausible`.

Publish proven and strong defects. Keep plausible concerns as questions in the local report unless the user asks to publish questions, or the answer is an open decision that holds the change. Report unresolved hypotheses as evidence gaps, not findings. Consolidate repeated manifestations under one root cause.

`review_state.py normalize-finding --input FILE` issues the fingerprint from `path`, `invariant` and `anchor_identity`; never write one yourself.

Only these become resolvable threads: defects, and open decisions or required verification that hold the merge request. Advisory items, merge-order notes and pipeline or approval states go in the summary note, because an open thread blocks merging.
