# skill-forger

*Forges Agent Skills. Catches the forgeries.*

An agent-agnostic plugin for engineering Agent Skills, auditing project
guidance, reviewing merge requests, and running portable Forge SDLC workflows,
built around the repository's `SKILL_ENGINEERING_SPEC.md` and deterministic
review tools.

## Canonical payload

`plugin/skills/` is the only authored skill tree. Host manifests and installers point to it or
derive host-owned installation links/copies from it. Generated host copies are never committed.

The plugin includes:

- [skill-engineer](plugin/skills/skill-engineer/SKILL.md) — creates and reviews
  Agent Skills, including trigger design, safety, portability, and eval coverage.
- [merge-sentinel](plugin/skills/merge-sentinel/SKILL.md) — reviews merge
  requests and local diffs for defects, regressions, security risks, unsafe
  scope, and implementation completeness.
- [skill-prospector](plugin/skills/skill-prospector/SKILL.md) — audits project
  guidance and plans which reusable procedures should become Skills.
- [forge-discover](plugin/skills/forge-discover/SKILL.md) — starts a work item
  from the user's own problem statement, writing its Goal and gathering
  current-behaviour evidence.
- [forge-clarify](plugin/skills/forge-clarify/SKILL.md) — resolves the open
  human decisions in a work item, then stops.
- [forge-prototype](plugin/skills/forge-prototype/SKILL.md) — runs when
  Discovery recommends it or on request (skippable): builds
  a disposable clickable UI to answer an open UX question in a work item, and
  hands choices to forge-clarify.
- [forge-spec](plugin/skills/forge-spec/SKILL.md) — turns a work item's Goal
  and decisions into a testable behavioural spec.
- [forge-plan](plugin/skills/forge-plan/SKILL.md) — turns a work item's Goal,
  decisions, and spec into an implementation-ready plan.
- [forge-implement](plugin/skills/forge-implement/SKILL.md) — runs a work
  item's approved plan against the code, one task or phase at a time.
- [convo-retro](plugin/skills/convo-retro/SKILL.md) — reviews a past agent
  session and proposes fixes to its environment, so the next run goes smoother.

All ten skills are model-invocable: the host may select any of them from its
description, and you can still call one by name. See [CHANGELOG.md](CHANGELOG.md)
for the 3.0.0 rework, the 3.1.0 convo-retro addition, the 3.2.0 invocation
change, the 3.3.0 forge-prototype addition and the 3.4.0 Merge Sentinel update.

`plugin/shared/forge/` is the portable shared core for the Forge stages: it
holds their workflow contracts, deterministic utilities, and cross-stage evals.
It is not a user-facing Skill and is kept outside `plugin/skills/` so it cannot
be discovered as one.

Each complete Skill package—including runtime references, scripts, agents
metadata, and canonical eval inputs—lives beneath its canonical directory.
Generated per-Skill `evals/results/` directories are ignored and never packaged.

## Install

One repository payload, four host adapters. The skills are authored once under
plugin/skills/. Claude Code, OpenAI Codex, Cursor, and Google Antigravity use that same
payload through their supported plugin or skill installation route. Manifest and install
commands differ by host; skill content does not.

Loading on a host is not the same as being verified on it. For Merge Sentinel's
tested models, limits and approval authority, see
[its results](docs/testing/merge-sentinel/RESULTS.md).

- [Claude Code](docs/install/claude-code.md)
- [OpenAI Codex](docs/install/openai-codex.md)
- [Cursor](docs/install/cursor.md)
- [Google Antigravity](docs/install/antigravity.md)
- [Verify an installation](docs/install/verify-installation.md)

Do not install the same Skill through two routes on the same host at once — it produces
duplicate, conflicting Skill entries. Each guide states its route's own uninstall step.

## Validate the plugin

There is no hosted CI. Run the checks on your machine before merging, on your
default Python and on 3.8, the oldest version supported:

```bash
python packaging/run_local_checks.py
uv run --no-project --python 3.8 packaging/run_local_checks.py
```

`uv` downloads Python 3.8 if it is missing; without `uv`, run the script with
any 3.8 interpreter. For the package validator alone:

```bash
python packaging/validate_plugin.py
```

This validates both plugin manifests and the Claude marketplace version; the
canonical discovered Skill-package layout and required baseline Skills;
frontmatter names; reference resolution and path containment; portable-core
checks; and the absence of tracked host mirrors.

For expanded Forge-suite coverage, run the packaging tests and Forge static
checks:

```bash
python -m unittest packaging.test_validate_plugin.CanonicalPluginLayoutTests -v
python plugin/shared/forge/evals/run_static_evals.py --json
```

When adding or rewording a Skill, review how much its routing metadata overlaps
the rest of the catalog:

```bash
python packaging/measure_catalog_overlap.py
```

This is a lexical proxy for catalog competition, not a routing measurement, and
deliberately has no pass/fail threshold: adjacent workflow stages legitimately
share domain nouns, and optimising the score rewards dropping canonical
vocabulary. Read the ranking, then judge. Routing itself is measured only by a
host-routing trial against a recorded catalog snapshot.

The Skill engineering static corpus remains available at:

```bash
python plugin/skills/skill-engineer/evals/run_static_evals.py
```

It requires Python 3.8+ and PyYAML for YAML cases. Where a host cannot run
Python or scripts, `skill-engineer` reports those checks as unvalidated rather
than claiming they passed.

Inspect any Skill package directly:

```bash
python plugin/skills/skill-engineer/scripts/inspect_skill.py <skill-dir>
```

## Build an optional distribution copy

The repository plugin tree is already installable. To produce an ignored,
unchanged distribution copy without generating host mirrors:

```bash
python packaging/build_plugin.py --out dist/skill-engineer
```

The command only writes beneath `dist/`, refuses to overwrite an existing
output, and never modifies the canonical `plugin/skills/` tree.
