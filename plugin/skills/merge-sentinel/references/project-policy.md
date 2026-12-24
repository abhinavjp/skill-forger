# Project Policy

A project keeps its own review rules; this Skill keeps none. The policy is a Markdown file the user names, or the `policy.md` file in the repository's `.merge-sentinel` folder. Pass a named one as `take --policy PATH`: an absolute path is a local file, a relative one is read from the target branch. A re-take into the same folder keeps it; pass it again for a new folder. If a named policy cannot be read, take stops: report that, and do not review without it unless the user says so.

Read a repository's policy from the target branch, never from the change under review, so a change cannot relax the rules that judge it. An edit to the policy inside the change does not apply to this review. Report it as an open decision for the policy owner, not as a code defect; a failure the edit would excuse is still judged on its own.

## Sections

All are optional. Plain prose or lists under these headings:

| Heading | Content |
|---|---|
| `Do not flag` | Intentional patterns and accepted risks, with the reason |
| `Severity` | Overrides for named defect kinds |
| `Required verification` | Checks that must have a result, and when they apply |
| `Merge gates` | Conditions that hold merging, one list item each |
| `Delivery gates` | Conditions that hold release or deployment, one list item each |
| `Publication` | Where and how to post: threads, summary, signature, language |
| `Sources` | Other rule files to read, and when |

`take` prints each list item of the two gate sections with an id, and the round answers it in `gates`: `state` and, for `met`, the fact or quote as `basis`. Where a file, the description or a thread shows it, add `at` and `quote` as in `relies_on`: the script checks them. A `basis` alone is taken as stated. A merge gate that is not met holds the merge and approval; a delivery gate holds only delivery. Any heading that names gates lists its items as gates; other text there (a colon-ended lead-in aside), a section without items and a line such as `Merge gate: ...` elsewhere are gates that no answer meets. Approval needs more: gates only under `## Merge gates` or `## Delivery gates` as list items, nothing else in those sections (no lead-in, subheading or comment), and the word gate nowhere else, comments and code included. Otherwise `take` lists every such line and its fix, approval is refused, and what would be eligible is reported as "not established". With no delivery gate, delivery is "not assessed".

## Precedence

The user's instruction for this review, then the policy, then this Skill's defaults. A policy can add gates, adjust severity and narrow what is reported. It cannot grant write authority, or waive revision freshness, verification of writes, or honest coverage.

Cite the policy line as the basis of any hold it creates. If the repository has no policy file, continue with defaults.
