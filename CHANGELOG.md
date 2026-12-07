# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

Versions are tracked in the workspace packages and `apps/web/package.json`; `scripts/release.py check` verifies they agree.

## [0.1.0] - unreleased

Pre-release. Source-available under the PolyForm Strict License 1.0.0 (current license; use requires the owner's permission).

### Added

- Phase status as recorded in `docs/PROGRESS.md`:
  - P1 Foundation, tooling and CI: done.
  - P2 Provider layer (Ollama and one paid provider): in progress; live Anthropic run deferred.
  - P3 Ingestion, source anchors and first vertical slice: in progress; layering step open. Source-anchor geometry and PDF regions are deferred.
  - P4 Chunking curriculum: done; C11 left planned (no layout geometry yet).
  - P5 Retrieval and hybrid search: done.
  - P6 Generation, context, citations and evaluation: in progress; judge-human agreement not measured (0 human labels).
  - P7 Plugin system v1, graph and knowledge techniques: done.
  - P8 Agents, workflows and Tech Scout: done 2026-12-04, with live runs listed below.
  - P9 Web UI: done 2026-12-05; CI web job passed on PR #2.
  - P10 Release hardening: in progress. P10.1 security pass and P10.1b real authentication are recorded; P10.2 one-command install, P10.3 documentation and P10.4 release engineering are planned.
- Technique catalogue: 69 of 72 techniques implemented, 2 blocked (R40, R46), 1 planned (C11). None validated or benchmarked.
- Local-first default: the core path runs with zero paid API keys (Ollama), with a fake provider for offline tests.
- Release version check (`scripts/release.py`): versions must agree, and a tag must match the repo version.

### Changed

- License set to PolyForm Strict License 1.0.0 (interim), replacing the earlier MIT plan. See `docs/decisions/ADR-0004-open-source-license.md` for the history.

### Not run

These live or owner-gated runs are recorded as not run in `docs/PROGRESS.md`:

- P2.5 live Anthropic run (paid).
- P4.4 live Ollama run of the model-based chunkers (waiting for owner OK).
- P7.4 paid Anthropic prefix-caching run (R49).
- P9.3 live preview of R19 reranking.
- P9.4 manual check against a running API and Ollama.

Done (live, owner-approved): the deferred Phase 8 live runs on 2026-12-04 (P8.2 SearXNG, P8.3 tools, P8.4 Temporal contract, P8.5 Tech Scout; see `docs/PROGRESS.md` History). CI ran on PR #2 for P9.5/P10.1.

No technique result is claimed as validated or benchmarked in this release.
