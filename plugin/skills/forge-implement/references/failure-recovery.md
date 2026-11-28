# Failure recovery

The shared contract owns checks, retry, and blocked dependants. In addition:

| Event | What to do |
| --- | --- |
| A task's proof fails | Record `FAIL`, leave it out of the commit, and diagnose inside that task's write scope. |
| A check was already failing before this work | Record it as baseline, not this task's failure. |
| A failure you cannot classify | Report it as `FAIL` or `[!]` rather than retrying. |
| Plan and code disagree | Mark `[!]`, block dependants, stop that line of work, and say what disagreed. |

Keep the evidence: do not widen scope, rewrite history, or relabel a failure.
After a block, report only what the user needs to decide next, and leave
reverting, cleaning, pushing, and pull requests to them.
