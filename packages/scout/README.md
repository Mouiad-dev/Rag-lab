# packages/scout

Tech Scout: fetchers (arXiv, GitHub search, allowlisted feeds), dedup, triage with structured output, cited reports and `proposed` catalogue entries. It never edits the repository or the catalogue. See `docs/decisions/ADR-0003-in-app-tech-scout.md` and `docs/techniques/lessons/P8.5-tech-scout.md`.

## Usage

Offline dry run (synthetic fixtures, scripted fake model, no network):

```bash
uv run python -m rag_foundry_worker.scout_cli run --dry-run --fixtures tests/scout/fixtures/dry_run --store memory --model fake
```

Options: `--model none` (keyword digest, no model), `--store db` (needs `RAG_FOUNDRY_DATABASE_URL`), `--config PATH`, `--catalogue PATH`.

The worker registers the `scout.run` job and seeds the weekly schedule (Monday 06:00 UTC) once `RAG_FOUNDRY_SCOUT_CONFIG` points at a Scout config (start from `config/scout.example.json`). The review API is under `/api/v1/projects/{project_id}/scout`.

## Environment variables

| Variable | Meaning |
|---|---|
| `RAG_FOUNDRY_SCOUT_CONFIG` | Path to the Scout config. Without it the Scout does not run. |
| `RAG_FOUNDRY_PROVIDERS_CONFIG` | Path to the providers config (needed when `model_profile` is set). |
| `RAG_FOUNDRY_TECHNIQUES_CATALOGUE` | Path to `config/techniques.json` (needed in the Docker image). |
| `RAG_FOUNDRY_SCOUT_SCHEDULE` | `0` disables the weekly schedule. On by default. |
| `GITHUB_TOKEN` | Optional. Raises the GitHub search limit. Read by worker Settings (`GITHUB_TOKEN` or `RAG_FOUNDRY_GITHUB_TOKEN`) and passed to the fetcher; never logged. |

Default triage profile is `local-chat` (Ollama, no keys, USD 0). The paid `anthropic-haiku` profile is opt-in through `model_profile`.

## Source limits

arXiv: one request per 3 s. GitHub search: 10 per minute without a token, 30 with one (default interval 6 s). Feeds: 1 s. Feed hosts must be added to `allowed_outbound_domains` and `sources.feeds.allowlist`.

Live test (owner, not run yet): `RAG_LIVE_SCOUT=1 uv run pytest tests/live/test_scout_live.py -m live -v -s -p no:cacheprovider`.
