# RAG Foundry

A source-available, provider-agnostic lab for retrieval and knowledge techniques: RAG, GraphRAG and knowledge graphs, CAG/KAG, caching, agentic workflows, and whatever comes next. Ingest your documents, compare techniques side by side, inspect every intermediate step, and get answers with exact source citations. The product UI supports Arabic and English.

> **License: source-available under the PolyForm Strict License 1.0.0.** You may read the code. Any use requires the owner's written permission. Changes are accepted only as pull requests to this repository.

> **Status: pre-release (0.1.0, unreleased).** 69 of 72 techniques are implemented, 2 are blocked and 1 is planned. None is validated or benchmarked. Phase and step status, with exact commands and results, is in [docs/PROGRESS.md](docs/PROGRESS.md).

## Goals

- **Any model provider.** Local (Ollama, LM Studio, vLLM) or paid APIs (Anthropic, OpenAI, Google, Mistral, Moonshot Kimi and others), chosen per pipeline stage. The local path needs no paid keys.
- **Techniques as plugins.** 72 catalogued techniques. A new technique is a plugin plus a catalogue entry, with no core changes.
- **Tech Scout.** An in-app agent proposes new techniques from arXiv, GitHub and official blogs, with citations and a cost cap. A human approves each proposal.
- **Evidence first.** Source anchors, per-case evaluation and honest status for every technique.

## Quickstart (for permitted users)

Use requires the owner's permission (see [License](#license)).

### Prerequisites

- Docker with Compose v2.
- Python 3.12 for the quickstart script.
- Disk space for the two Ollama models: about 8 GB in total (chat about 6.6 GB, embeddings about 1.2 GB). Only needed with `--pull-models`.
- No paid API key and no external identity provider.

### Run it

```bash
git clone <repository-url> rag-foundry
cd rag-foundry
python scripts/quickstart.py --pull-models
```

The script creates `.env` with a random database password (the password is not printed), starts the stack with Ollama, pulls the two local models, creates the first admin token, uploads a small sample document in each language, and asks a question with a cited answer.

- The admin token is printed **once**, between the lines `Your admin token (shown once, save it now):`. Save it then. It is not written to disk or to the log.
- Without `--pull-models`, the script does not download models. Pull them later with the manual steps below.
- `--pull-models` downloads several GB and is opt-in. The script asks before it downloads unless you pass `--yes`.
- Other flags: `--compose-file FILE` (repeatable, passed as `-f`), `--yes`, and `--smoke` (CI mode: masks the token and fails without citations). Run `python scripts/quickstart.py --help` for the list.

### The manual steps behind the script

```bash
docker compose --profile ollama up -d --build --wait
docker compose exec ollama ollama pull gemma4:e4b
docker compose exec ollama ollama pull bge-m3
docker compose run --rm api rag-foundry-auth bootstrap
```

`bootstrap` prints the admin token once, as above. Auth is on by default (`RAG_FOUNDRY_AUTH_MODE=tokens`).

The default models are `gemma4:e4b` (chat) and `bge-m3` (embeddings). Their licenses are listed in [docs/guide/PROVIDERS.md](docs/guide/PROVIDERS.md); check them before you redistribute anything.

## Optional: web UI (development step)

The web UI is a development step, not part of the compose stack. Run it against the local API as described in [apps/web/README.md](apps/web/README.md):

```bash
uv run rag-foundry-api        # repo root; API on its configured port
cd apps/web && npm ci && npm run dev
```

Requires Node.js 26, or Node.js 24.15 or later. Open the dev server, choose **Sign in**, and paste your admin token into the sign-in dialog. The token is kept in memory and `sessionStorage` for the browser session only.

## Troubleshooting

- **Port 8000 is busy.** Set `API_HOST_PORT` in `.env` to a free port, then restart the stack.
- **A model is missing.** If a model was not pulled, pull it with `docker compose exec ollama ollama pull <model>` (`gemma4:e4b` or `bge-m3`), then retry.
- **The admin token is lost.** Rerun `docker compose run --rm api rag-foundry-auth bootstrap`. It creates a new admin token only when no admin token exists; the CLI exits with code 2 otherwise. Restrict database access, because anyone who can run bootstrap against the database can create an admin token. See [ADR-0030](docs/decisions/ADR-0030-authentication-and-approver-separation.md).
- **The web UI does not accept the token.** Paste the whole token, with its `ragf_` prefix, and check that the API is the one you started. Do not paste tokens into tickets, chats or screenshots.

## Repository checks

```bash
python scripts/verify_package.py
python -m unittest discover -s tests/hooks -v
python scripts/build_flow.py   # regenerate docs/flow/index.html after editing config/pipeline_stages.json
uv run python scripts/export_openapi.py   # regenerate apps/api/openapi.json after API changes
uv sync --locked               # install the uv workspace (requires uv >= 0.7.9)
uv run python scripts/tasks.py check   # all repo checks, ruff lint and pytest; stops at first failure
uv run pytest
uv run ruff check .
```

## Documentation

| Topic | Link |
|---|---|
| User guide | [docs/guide/USER_GUIDE.md](docs/guide/USER_GUIDE.md) |
| Provider guide | [docs/guide/PROVIDERS.md](docs/guide/PROVIDERS.md) |
| Plugin guide | [docs/techniques/PLUGINS.md](docs/techniques/PLUGINS.md) |
| Lesson index | [docs/techniques/lessons/INDEX.md](docs/techniques/lessons/INDEX.md) |
| Guides overview | [docs/guide/README.md](docs/guide/README.md) |
| Progress | [docs/PROGRESS.md](docs/PROGRESS.md) |
| Architecture summary | [docs/architecture/SUMMARY.md](docs/architecture/SUMMARY.md) |
| Full architecture | [docs/architecture/PROJECT_ARCH.md](docs/architecture/PROJECT_ARCH.md) |
| Roadmap | [docs/plan/ROADMAP.md](docs/plan/ROADMAP.md) |
| Technique catalogue | [docs/techniques/TECHNIQUE_CATALOG.md](docs/techniques/TECHNIQUE_CATALOG.md) |
| Decisions (ADRs) | [docs/decisions/](docs/decisions/) |
| Changelog | [CHANGELOG.md](CHANGELOG.md) |
| Building with Claude Code agents | [docs/plan/AGENT_WORKFLOW.md](docs/plan/AGENT_WORKFLOW.md), [docs/HOOKS.md](docs/HOOKS.md) |
| Sources | [docs/SOURCES.md](docs/SOURCES.md) |

## Contributing

Changes enter the repository only as pull requests. See [CONTRIBUTING.md](CONTRIBUTING.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) and [SECURITY.md](SECURITY.md).

## License

Source-available under the PolyForm Strict License 1.0.0. Copyright 2026 Mouiad Ali. Use needs the owner's written permission; changes only via pull requests (see [CONTRIBUTING.md](CONTRIBUTING.md)).

See [LICENSE](LICENSE) for the full text and ADR-0004 in [docs/decisions/](docs/decisions/) for the decision.
