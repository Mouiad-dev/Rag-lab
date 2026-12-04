# ADR-0003: In-app Tech Scout

Date: 2026-10-26
Status: accepted (implemented at roadmap P8.5; schedule and budget defaults confirmed by the owner on 2026-11-30, see Implementation (P8.5))

## Context
Retrieval and knowledge techniques change quickly. Users want the app to notice new techniques weekly, compare them with the catalogue and roadmap, and propose additions, without an agent changing the plan or code on its own.

## Decision
1. **Where it runs.** A scheduled job in `apps/worker`, code in `packages/scout`. Default schedule weekly (Monday 06:00 UTC), configurable; manual "run now" and dry-run modes.
2. **Model.** Default profile `anthropic/claude-opus-5-5` (Claude Opus 5.5) through the provider layer (ADR-0001); any profile with `structured_output` can be selected, including local Ollama models. An optional cheaper triage profile can screen candidates before the main model.
3. **Pipeline.**
   - Fetch (deterministic, no LLM): arXiv API (for example cs.IR, cs.CL with retrieval/graph/RAG terms), GitHub search (topics and recent repositories above a star threshold), allowlisted official blogs and RSS feeds. Respect rate limits and terms of each source.
   - Normalize and **dedup**: canonical URL, arXiv ID, DOI, GitHub `owner/repo`, normalized title hash; compare against catalogue `primary_source`, earlier Scout findings and the rejected list. Embedding similarity to catalogue entries flags near-duplicates and variants.
   - Triage with structured output: category, mechanism summary, novelty vs nearest catalogue entries, maturity (paper only / code / production use), suggested roadmap phase, confidence.
   - Report: Markdown + JSON stored in the app database, with every claim tied to a source URL and retrieval date. No proposal without a source.
   - Proposals: new catalogue entries with `catalog_status: proposed` in the app database.
4. **Human approval.** A reviewer accepts, rejects (with reason, used for future dedup) or defers in the UI/API. Acceptance can export a JSON patch for `config/techniques.json` that a maintainer applies through a normal PR. The Scout never edits the repository, roadmap, catalogue file or code, and never opens PRs or issues.
5. **Cost caps.** Per-run hard caps on USD, tokens, fetched items and LLM-triaged items (defaults in `config/scout.example.json`). On reaching a cap the run stops and reports partial results. Usage goes to the provider usage ledger.
6. **Security.** Fetched content is untrusted: it is passed as data, never as instructions; the Scout has no tools beyond allowlisted fetchers; no code execution; outbound domains allowlisted; no private documents are sent in queries.

## Alternatives
- External scheduled agent (CI cron or a Claude Code routine) editing the repo: simpler to start but outside the product, needs repo write access, and does not help users of the app.
- Pure keyword RSS digest without an LLM: cheap and safe, but weak at novelty comparison. Kept as dry-run fallback when no model is configured.

## Consequences
- Requires the scheduler and durable jobs from P8.4.
- Default Opus usage has a real cost; local-model mode is available and the cap is enforced.
- Output quality depends on sources and model; proposals are suggestions, not validated techniques.

## Evidence
Check arXiv API and GitHub search API terms and rate limits at P8.5. Measure dedup precision on a hand-labelled set of past findings before enabling weekly runs by default.

## Implementation (P8.5)

Status stays accepted. Code is in `packages/scout`, `apps/worker` (`scout.run`, schedule, dry-run CLI) and the review API. Not run live yet (owner deferred live runs until Phase 8 is done); see `docs/evidence/P8.5/`.

Owner decisions of 2026-11-30:
- D-SCOPE: every run, finding, proposal and key is scoped to (tenant, project).
- D-MODEL: the Opus default in Decision point 2 was replaced by the local profile `local-chat` (Ollama `gemma4:e4b`, structured output). The paid `anthropic-haiku` profile is opt-in. No unpriced Opus default.
- D-SCHEDULE: the weekly schedule is ON by default; `RAG_FOUNDRY_SCOUT_SCHEDULE=0` disables it. The owner chose this before the hand-labelled dedup precision set exists, although the Evidence section asked for the set first. The Scout still only runs once `RAG_FOUNDRY_SCOUT_CONFIG` is set. The labelled set stays an open item.
- D-SOURCES: arXiv API, GitHub search (optional `GITHUB_TOKEN`, env only) and feeds are approved; the feed host allowlist starts empty.
- D-DRYRUN: dry-run findings are stored but never count as seen, so a later run does not skip them.
- O3: the USD cap is per scheduled run across all attempts; a failure after the first model call is not retried. Known gap: a worker crash or lost lease after spend starts a new attempt with a fresh budget, so one fire can exceed the cap (open item; the default triage model is local, so no paid spend).
- O1: the provider adapters changed to support structured output (P8.5-03b).
- D-MIGRATION: migration `0016_scout` approved (P8.5-05).
- D-API-AUTH: the review API is approved; decisions record the dev actor `local-dev` until real authentication (P10.1) (P8.5-07).

Terms and limits checked by the orchestrator on 2026-12-01:
- arXiv API terms of use, https://info.arxiv.org/help/api/tou.html: legacy API, at most one request every 3 s, one connection at a time, no circumventing limits.
- arXiv API user manual, https://info.arxiv.org/help/api/user-manual.html: 3 s delay between calls; at most 2000 results per slice.
- GitHub Terms of Service, https://docs.github.com/en/site-policy/github-terms/github-terms-of-service, section H (API Terms): excessive requests can suspend access; do not share tokens to evade limits.
- GitHub search API, https://docs.github.com/en/rest/search/search: 30 requests per minute authenticated, 10 unauthenticated; 1000 results per query.

Config defaults: arXiv interval 3 s, GitHub 6 s, feeds 1 s.

## Implementation note 2026-12
- Triage carries `relevant`; an unrelated item gets the `off_topic` outcome (migration 0017), no proposal, and its keys are marked seen.
- The triage schema uses enums for category, nearest ids, maturity, phase and claim URL; arXiv categories narrowed to cs.IR and cs.CL.
- Proposals stay `proposed` only and every claim keeps its cited URL and retrieval date; those rules are unchanged.
