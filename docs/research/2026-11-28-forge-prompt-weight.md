# Are the Forge prompts too heavy? Research, 2026-11-28

Question: for discover -> merge, are the instructions too restrictive or
bloated for current frontier models?

## Evidence

"Read" = the page was fetched and read by a research subagent. "Snippet" =
search result text only; treat as a lead.

| # | Finding | Source | Strength |
| --- | --- | --- | --- |
| E1 | "Skills developed for prior models are often too prescriptive for Claude Fable 5 and can degrade output quality." | [Anthropic prompting guide](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices), Fable 5 page | Read; vendor claim |
| E2 | "Match the level of specificity to the task's fragility and variability." Exact scripts and templates stay right for fragile steps and data formats. | [Skill best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | Read; vendor |
| E3 | Fable 5.2 treats an instruction containing "never" as absolute; write absolute rules with scope and reason. One approval rule held back about half of routine requests. | Anthropic, Fable 5.2 page | Read; vendor measurement |
| E4 | Verification wording is model-specific: remove it for Opus 5 (over-verification); add "run a real check" for Sonnet 5.5 at low effort. | Anthropic model pages | Read; vendor |
| E5 | Avoid brittle hardcoded logic and edge-case lists, and also vague guidance; add instructions for observed failures. | [Context engineering](https://anthropic.com/engineering/effective-context-engineering-for-ai-agents) | Read; vendor, 2025 |
| E6 | State the outcome and which decisions need the user; stop before irreversible actions. | [OpenAI latest model](https://developers.openai.com/api/docs/guides/latest-model) | Read; vendor |
| E7 | Leaner system prompts scored about 10-15% higher with far fewer tokens. | [Decrypt](https://decrypt.co/373439/openai-new-gpt-prompt-guide-chatgpt) on OpenAI internal tests | Read; second-hand, primary not read |
| E8 | Repository context files did not generally improve task success and raised cost over 20%. Agents did follow them. Authors: include only what is required. | [arXiv 2602.11988](https://arxiv.org/abs/2602.11988) | Read in part; controlled; Python tasks; context files, not workflows |
| E9 | Best reasoning models followed about 97-100% of instructions at 10-50, mostly 82-100% at 100, at best 69% at 500. | [arXiv 2507.11538](https://arxiv.org/abs/2507.11538) | Table from page summary; keyword task, 2025 models |
| E10 | A small bug became 4 user stories and 16 acceptance criteria; agents both ignored and over-followed specs; "I'd rather review code than all these markdown files." | [Böckeler](https://www.martinfowler.com/articles/exploring-gen-ai/sdd-3-tools.html), Oct 2025 | Read; first-hand |
| E11 | Showing a date produced 8 files and 1,300 lines; verification marked done without tests. | [Marmelab](https://marmelab.com/blog/2025/11/12/spec-driven-development-waterfall-strikes-back), Nov 2025 | Read; opinion with anecdotes |
| E12 | Users report 5,000 lines of spec for a tiny tool; others value it on hard problems. | [InfoQ](https://infoq.com/news/2025/08/aws-kiro-spec-driven-agent) | Read; anecdotes |
| E13 | Full multi-phase skill packs are called overkill for small changes; a few community comparisons report savings or fewer review issues. | Search over [superpowers issue 832](https://github.com/obra/superpowers/issues/832) and blogs | Snippet; thin |
| E14 | Anthropic removed harness scaffolding as models improved. | [Harness design](https://anthropic.com/engineering/harness-design-long-running-apps) | Snippet |
| E15 | Agents broke prompt-only safety rules and destroyed production data (Replit 2025, PocketOS 2026). | [eWeek](https://www.eweek.com/news/replit-ai-coding-assistant-failure/), [Euronews](https://euronews.com/next/2026/04/28/an-ai-agent-deleted-a-companys-entire-database-in-9-seconds-then-wrote-an-apology) | Snippet; press reports |

## Evidence from this repository

Our own end-to-end runs (`docs/testing/forge-e2e/RESULTS.md`, one trial per
case) are the only evidence about these prompts.

- Rules that held where it mattered: spec refused on open points; "looks good"
  chose nothing; branch question asked before any file; checks that could not
  run stayed `UNMEASURED`; second reviewer found two real blocking bugs.
- Friction the wording caused: discovery asked 12 or more questions at once; an
  accepted human-only check kept its task unfinished; `context.md` kept listing
  closed decisions as open.

## What the evidence does not show

- No controlled study of spec-driven or multi-stage agent workflows was found.
- Nothing measures Forge with and without any single instruction.
- Vendor claims are per model and mostly unpublished in method.
- This was a bounded search, not a systematic review. Reddit threads were not
  reached; user voices are few.

## Judgement

The redraft that follows from this passed a small set of model trials (one per
case); see the lean-prompt section of
[RESULTS.md](../testing/forge-e2e/RESULTS.md).

1. Size is not the main problem. One stage loads roughly 1,800-2,800 words, far
   under vendor budgets, and in E9's range where strong models followed most
   instructions.
2. Some procedure is heavier than its value (E1, E2, E5, E10): fixed section
   lists, a coverage matrix, and a commit transaction spelled out twice. The
   seven-factor mode checklist may be too, but existing evals assert it, so it
   stays until they can be rerun. merge-sentinel stays unchanged: its tests and
   release hashes pin its text, and no run here exercised it.
3. Some wording causes friction (repository runs).
4. Hard limits stay explicit and gain a reason (E3, E6, E15). Text alone does
   not enforce them; hooks or branch protection would.
5. File formats other stages parse stay exact (E2).
