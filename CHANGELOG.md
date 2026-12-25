# Changelog

## 3.4.0 — Merge Sentinel 0.2.0: fewer false holds, scoped authority, less work

- **Four results instead of one verdict**: code verdict, merge eligibility,
  delivery eligibility and advisory. Every hold names its basis, its scope and
  what clears it. Advisory items never become resolvable threads.
- **Authority carries over, narrowly.** A grant records repository, merge
  requests, operations and an optional revision, and holds for follow-ups.
- **Depth follows risk.** A small, low-risk review loads `SKILL.md` only. The
  expansion-lease queue is no longer required.
- **Fixes are checked before they are proposed** against other callers,
  consumers and local conventions.
- **Less noise.** Passes are given the requirements and recorded decisions.
  An unread source alone is not a finding, a missing test or screenshot is
  advisory, and severity follows ordinary use. The review brief traces each requirement,
  checks callers and screen states, and refutes before keeping a finding.
  Merges, issue updates and messages have
  their own short rule in `references/publication.md`.
- **Project policy contract** (`references/project-policy.md`), read from the
  target branch. A policy can add gates, never grant writes.
- **Validators**: `grant`, `revoke`, batch `validate`, `record`, `status`;
  already-raised findings are skipped; abandoned locks expire; fingerprints are
  now actually issued; `reconcile` keeps conclusions until a dependency changes.
- **The script computes the result.** Items are typed, `verdict.py` and
  `publish.py` derive the verdict, holds and approval permission, and a
  suggestion that would hold the change is refused.
- **A held finding keeps its thread however it is typed or placed.** An item of
  any type with the thread's title, or a High or blocking item with no usable
  path or line, stops the reviewer resolving its own thread. A renamed file
  counts under both its names.
- **Only blocking findings block.** Each finding carries severity, origin,
  status, `blocks` and why. A confirmed blocker means changes required, an
  unconfirmed one (failing path traced) is a deciding question, the rest are
  comments ("approve with comments"). "Not verifiable here" never blocks; it is
  listed as not checked, and makes the review incomplete when it covers a stated
  requirement. Setting a finding aside has limits: any High or above marked
  non-blocking gives a reason of four words or more, an introduced Blocker or
  Critical cannot be, "not verifiable here" marked blocking is refused, and
  "pre-existing" on an added line says why. While a relied-on fact is open, an
  unchecked High or above names the requirement it covers or "none". A thread
  whose listed finding is re-rated non-blocking, with its reason, can be
  resolved. Merge-order words no longer retype a confirmed defect. The snapshot lists git repositories nested under or beside the
  checkout, and unverifiable or "not found" claims say where they searched.
- **Writes and approval held to what is still true.** `publish.py` reads the
  head, target, title, description, policy, the documents the policy names,
  cited requirement documents on the target branch and the grant again before
  every write, and stops what they no longer cover ("NOT SENT", "STOPPED: N
  written, M not sent"). Linked blob documents, with or without `/-/`, documents
  absent at head and a target copy that differs from head are watched and shown.
  A policy-named document unreadable at snapshot holds approval only and is
  named; one that changes or stops being readable stops the writes. Approval also waits for this reviewer's own threads, a
  mergeable, non-draft request, notes as the review read them (this account's
  included unless the tool signed them), unchanged labels and checkboxes and,
  under a merge gate, a pipeline not turned from passing. It says
  which grant conditions were only declared and which issues were not read. A thread closes only on words
  shown to be newer than it: unsigned threads at the current head, unpositioned
  threads and moved flagged lines get a reply instead. Only "settled" counts as
  settled, the input cannot set the script's own values, and a signature line
  cannot be written by hand. A policy with a gate in prose names every line to
  fix.
- **Publisher fixes** found on a real GitLab: no second summary when only
  provider facts change, resolve works again after a reopen, and merge facts are
  read again after an approval.
- **Evidence before approval.** Every reviewable diff must have been shown,
  cited documents are shown or must be read, an approval quotes what it relies
  on, unreadable content gives "incomplete", and published text cannot claim
  more than the result. "approve with mandatory changes" is now "changes
  required". Approval is off on every host unless
  `MERGE_SENTINEL_APPROVAL=allow` is set. A write that fails three times
  stops.
- **Not qualified for approval.** The sixth sealed set failed: keep approval
  with a person.
- **Known limit:** non-Claude models under Cursor can still write "ready to
  merge" in their own summary, for example on a file the script could not read.
  The script refuses their approvals, but a connector with write access bypasses
  it, so give such hosts a read-only token. See
  `docs/testing/merge-sentinel/RESULTS.md`.
- **Behavioural evals** with a mock provider, under
  `plugin/skills/merge-sentinel/evals/behavioural/`. They cost model usage and
  are run by hand; `run_local_checks.py` now runs the free Merge Sentinel tests.

### Compatibility

- The `authority == operation` form of `validate_publication.py` still works only
  for requests with no `target`, on a ledger with no grants. A request that
  names a target needs a grant.
- With a target, `approve` also needs `code_verdict: "approve"`.
- An `attempt` answer reserves the write. Validating it again before `record`
  is refused.
- `normalize-finding` now requires `path` and `invariant`, and returns a
  `fingerprint`.
- New `scripts/snapshot.py` and `scripts/publish.py` fetch a merge request's
  evidence in one call and publish an authorized round in one command. They need
  a GitLab token or `glab`; the token goes only to the host you configured.
- References `gitlab-transport.md`, `finding-contract.md` and `summary-agent.md`
  are replaced by `evidence.md` and a shorter `SKILL.md`.
- Release gate: precision and duplicate rate must be held, not exceeded, when
  the previous version is already perfect.
- Findings are written for the developer: severity and title, then Issue, Why
  and Fix in plain English. `publish.py` renders them, and the summary note, from
  fields; inline findings no longer take free text.
- The snapshot lists where changed names are used outside the diff.
- A finding already raised at the same place is not posted again.
- A question that decides whether a change is correct now blocks approval.
- `take` makes its own snapshot folder, so reviews running side by side cannot
  overwrite each other; `--out` is only for snapshotting the same change again.
- The snapshot names the unchanged files by folder; a large repository lists the
  root, the changed folders and the other folders' file counts.
- The reviewer is told to search before asking, to treat a broken written
  requirement as a defect, to reopen an unfixed resolved thread, and to hold
  only the merge request that must wait in a merge order.

## 3.3.0 — forge-prototype: click it before you specify it

Adds a tenth Skill, `forge-prototype`, and bumps the plugin to 3.3.0.

- **forge-prototype** is a Forge step that runs when Discovery's assessment
  says Recommended, or on request; the user can skip it. For one work item it builds a
  disposable, locally runnable UI in `prototype/`, logs observations in a
  non-binding `prototype-decisions.md` ledger, and routes every choice through
  forge-clarify into `decisions.md`. Forge never commits those two artifacts.
- **One new stop.** On a protected branch it asks before writing its first file.
- **Only forge-implement leaves a protected branch by itself.** Earlier Forge
  steps write on the current branch, so forge-prototype's question is reached;
  nothing is ever committed to a protected branch.
- **Prototypes look like the product.** The contract asks for existing styles and
  formats, phone-width and keyboard use, errors tied to fields, and a localhost
  server when the browser cannot open the file.
- **Fix:** forge-discover creates a new work item without asking when none
  matches.
- **"Looks good" in a prototype review** continues the review and records no
  decision. Approval elsewhere is unchanged.
- **Fix:** forge-implement's commit checkpoint includes the work item's
  still-uncommitted Forge files, which the earlier wording left ambiguous. The
  ledger and `prototype/` stay uncommitted.
- **Edits to existing Skills.** forge-discover records a UI prototype
  assessment and leaves a "prototype first" decision open while closing the
  others; forge-clarify reads uncited ledger entries and records a chosen or
  dropped question with a behaviour line and `Source: P-###`; forge-spec is
  not ready while a ledger entry has no citing decision. The shared contract
  counts such an entry as an open decision. forge-plan settles an owed prototype
  or uncited entry before planning.
- **Checks run locally.** The GitHub Actions workflow is removed;
  `packaging/run_local_checks.py` runs its checks and the Forge eval checks.
- **Why its own Skill.** A forge-spec subsection would mix building with
  specifying, and a generic prototype skill lives outside this repository, so
  it cannot own `.forge` artifacts or the clarify handoff. The extra catalog
  entry is justified only if routing trials come out clean; they are
  `UNMEASURED` (no host-routing runner here). Revisit after they run.
- **Catalog overlap** (lexical proxy, not routing): closest pairs are
  forge-clarify 0.200, forge-plan 0.107, forge-spec 0.107, forge-implement
  0.097.
- **Known limit.** A requirement whose only proof is human observation ends
  `UNMEASURED` until a person runs it; the user may accept it by name.

### Lighter Forge prompts

Research: [docs/research/2026-11-28-forge-prompt-weight.md](docs/research/2026-11-28-forge-prompt-weight.md).

- **Judgment by default.** The shared contract says its rules are limits and
  file formats; method is the agent's, and artifacts scale to the change.
- **Behaviour change: accepted checks.** The user may accept a named
  `UNMEASURED` check; it stays `UNMEASURED`, is recorded in `progress.md`, and
  the task may be marked done. A `FAIL` cannot be accepted.
- **Behaviour change: easier question rounds.** forge-discover lists a choice as
  open when it changes behaviour, data, permissions, cost, or reversibility, not
  purely technical choices. forge-clarify orders questions by consequence and
  suggests an answer for each, so one reply can accept them all, except a
  prototype choice or the skip of an owed prototype, which the user names. One
  paired trial per request showed about the same number of decisions asked.
- **Behaviour change: the prototype gets to ask first.** A Recommended
  assessment lists the decisions the prototype is there to answer. They are not
  asked or suggested until it has shown their options, so "accept all" cannot
  settle them beforehand.
- `context.md`'s open list no longer conflicts with a later `decisions.md`.
- Fix: only forge-implement offers a commit, and forge-spec leaves its open
  questions to forge-clarify.
- **Shorter text, same intent:** impact coverage, decision frontier, spec shape,
  failure recovery, and the commit checkpoint, which now has one owner
  (forge-implement). forge-prototype's branch question lives in its own Skill.
- merge-sentinel and the packet headings are unchanged. Artifacts gain the
  optional `accepted:` line and the `Held for the prototype:` list.
- New free checks before any agent trial: `packaging/forge_lint.py` and more
  `check.py` graders.

## 3.2.0 — every skill is model-invocable

Minor version: no new Skill and no change to what any Skill does. The five
Forge Skills and `convo-retro` stop being user-only.

- **What changed.** Removed `disable-model-invocation: true` from `forge-clarify`,
  `forge-discover`, `forge-spec`, `forge-plan`, `forge-implement` and
  `convo-retro`, and deleted their `agents/openai.yaml` (the Codex
  `allow_implicit_invocation: false` pairing). All nine Skills can now be
  selected by the host from their descriptions, on every host, including
  Google Antigravity (which had no suppression switch anyway). Calling a Skill
  by name still works.
- **Safety unchanged.** The Forge stops (review-or-go, never push, never touch
  someone else's uncommitted changes) live in the Skill text, not in
  invocation suppression, so they apply however a Skill is started.
- **Evals.** The `implicit-suppression` trigger cases now expect selection
  (`implicit-selection`); their per-host suppression notes are gone. The
  packaging test now fails if any shipped Skill reintroduces the flag or the
  Codex policy.
- **Tooling kept.** `inspect_skill.py` and the `skill-engineer` rules still
  understand `disable-model-invocation` for other people's Skills; this plugin
  just no longer uses it.
- **Known deviation removed.** No shipped `SKILL.md` carries a host-only
  frontmatter field now, so the `skills-ref validate` exception noted under
  3.0.0 and 3.1.0 no longer applies.

## 3.1.0 — convo-retro: fix the environment, not the code

Adds a ninth Skill, `convo-retro`, and bumps the plugin to 3.1.0. No change to
the eight existing Skills.

- **convo-retro** reviews a past agent session and proposes fixes to its
  environment (checks, reviewer standards, pointers, tool or access changes,
  pruning). User-invoked and propose-only: it edits nothing.
- **Extractor script.** `scripts/session_signals.py` reads a session log
  read-only and prints redacted signals with `file:line` locators; `--context`
  prints a redacted view of one record. Claude Code and Codex logs are tested
  (Codex through `scripts/log_adapters.py`); the Cursor transcript reader is
  experimental, built on an unverified format; Antigravity logs are untested.
- **Host support** matches the Forge Skills (`disable-model-invocation: true`
  plus `agents/openai.yaml`):
  - **Enforced:** Claude Code, Cursor, Factory, OpenAI Codex.
  - **Not enforced:** Google Antigravity.
  - **Known deviation:** fails `skills-ref validate` by the accepted
    `disable-model-invocation` exception, as the Forge Skills do.
- **Credit.** Adapted from Matt Pocock's `retro` skill
  (https://github.com/mattpocock/skills, MIT).

## 3.0.0 — Forge: approval by the user's own words

Major version: the approval model changed, and plans/artifacts made under
2.x do not work with 3.x's Forge skills unchanged (see Migrating below).

### What changed

- **No more approval gates.** The user's own words ("go", "looks good",
  "implement the plan") are approval. There are no approval hashes, approval
  records, or a `workflow_state.py` script deciding this. See the shared
  [workflow contract](plugin/shared/forge/references/workflow-contract.md).
- **forge-discover writes the Goal.** It is now the entry point: it takes the
  user's problem in their own words and writes `## Goal` (problem, outcome,
  done when, not in scope) first in `context.md`. Only the user changes it
  afterward.
- **forge-plan and forge-implement fit together.** forge-plan writes a
  compact `plan.md` or a detailed `phases/` tree using six fixed packet
  headings (`Outcome`, `Write scope`, `Must not change`, `Changes`, `Proof`,
  `Depends on`); forge-implement reads exactly those. forge-implement no
  longer expects `spec.md` + `tasks.md`.
- **Simpler, shorter skills.** Every Forge `SKILL.md` is about 60 lines, each
  step ends "Done when", and "do not" is reserved for hard safety lines
  (never push, never touch someone else's uncommitted changes).
- **All five Forge skills are user-invoked**, not model-invoked: the user
  calls each one by name (`disable-model-invocation: true` in `SKILL.md`,
  paired with `agents/openai.yaml` for Codex). Host support:
  - **Enforced:** Claude Code, Cursor, Factory, OpenAI Codex.
  - **Not enforced:** Google Antigravity — the base Agent Skills spec has no
    Skill-level suppression switch there. Forge relies on a narrow,
    human-facing description instead and discloses this as intent, not a
    guarantee.
  - **Known deviation:** `disable-model-invocation` is outside the open Agent
    Skills spec's allowed frontmatter, so a Forge `SKILL.md` fails
    `skills-ref validate`. This is a disclosed, accepted exception (see R22 in
    `rules-portability.md`), not a defect — the inspector reports it as
    informational rather than an error, and reports a mismatch between the
    two invocation fields as a finding.
  - Three open Claude Code issues affecting this field are recorded as
    deviation evidence only, not spec: #26251, #78523, #43875.
- **`progress.md` replaces `evidence.md`.** One per compact plan, one per
  detailed phase. Checklist per task (`[ ]`/`[~]`/`[x]`/`[!]`) with `check:`,
  `changed:`, `deviation:`, `commit:` lines. Resume starts at the first box
  that is not `[x]`.

### Migrating an existing plan

1. Move the plan under `.forge/<work-item>/` (or your repo's own artifact
   convention) if it is not already there.
2. Add a `progress.md` next to it, following the shared contract's format.
3. Re-run forge-plan if the plan still uses `spec.md` + `tasks.md`, `commit_approval`, or approval-hash language — those are not read by 3.0.0's forge-implement.
