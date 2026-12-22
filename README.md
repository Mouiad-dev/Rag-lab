# RAG Foundry

A source-available, provider-agnostic lab for retrieval and knowledge techniques: RAG, GraphRAG and knowledge graphs, CAG/KAG, caching, agentic workflows, and whatever comes next. Ingest your documents, compare techniques side by side, inspect every intermediate step, and get answers with exact source citations. The product UI supports Arabic and English.

> **License: source-available under the PolyForm Strict License 1.0.0.** You may read the code. Any use requires the owner's written permission. Changes are accepted only as pull requests to this repository.

> **Status: pre-release (0.1.0, unreleased).** 69 of 72 techniques are implemented, 2 are blocked and 1 is planned. None is validated or benchmarked. Phase and step status, with exact commands and results, is in [docs/PROGRESS.md](docs/PROGRESS.md). Version 1.2.0 (sign-in, new web UI, cost and controls) is unreleased; see [CHANGELOG.md](CHANGELOG.md) for its limits and what was not run.

## Goals

- **Any model provider.** Local (Ollama, LM Studio, vLLM) or paid APIs (Anthropic, OpenAI, Google, Mistral, Moonshot Kimi and others), chosen per pipeline stage. The local path needs no paid keys.
- **Techniques as plugins.** 72 catalogued techniques. A new technique is a plugin plus a catalogue entry, with no core changes.
- **Tech Scout.** An in-app agent proposes new techniques from arXiv, GitHub and official blogs, with citations and a cost cap. A human approves each proposal.
- **Evidence first.** Source anchors, per-case evaluation and honest status for every technique.

## Quickstart (for permitted users)

The quickstart runs everything on your computer with local Ollama models. It needs no paid API keys.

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
- `--pull-models` downloads several GB and is opt-in. Without it, the script starts the stack, then stops if a model is missing and tells you which one.
- The script asks once before it starts the stack, unless you pass `--yes`. It does not ask again before it downloads models.
- Each run of the script creates a new admin token. Older tokens keep working until they expire or an admin revokes them.
- Other flags: `--compose-file FILE` (repeatable, passed as `-f`), `--yes`, and `--smoke` (CI mode: masks the token and fails without citations). Run `python scripts/quickstart.py --help` for the list.

### The manual steps behind the script

Copy `.env.example` to `.env` and set your own `POSTGRES_PASSWORD` (letters, digits and `- _ . ~` only). Then run:

```bash
docker compose --profile ollama up -d --build --wait
docker compose exec ollama ollama pull gemma4:e4b
docker compose exec ollama ollama pull bge-m3
docker compose run --rm api rag-foundry-auth bootstrap
```

`bootstrap` prints the admin token once, as above. Auth is on by default (`RAG_FOUNDRY_AUTH_MODE=tokens`).

The default models are `gemma4:e4b` (chat) and `bge-m3` (embeddings). Their licenses are listed in [docs/guide/PROVIDERS.md](docs/guide/PROVIDERS.md); check them before you redistribute anything.

## Web UI and sign-in

The web UI is not part of the compose stack yet. You run it with Node.js 26, or Node.js 24.15 or later, against the API you started above.

### 1. Turn on password sign-in (once)

Password sign-in needs a signing secret. After `.env` exists, add a random secret to it. This command does not print the secret:

```bash
python -c "import secrets; open('.env', 'a').write('\nRAG_FOUNDRY_JWT_SECRET=' + secrets.token_urlsafe(48) + '\n')"
```

Restart the stack:

```bash
docker compose --profile ollama up -d --wait
```

### 2. Create the first admin user (once)

```bash
docker compose run --rm api rag-foundry-auth bootstrap --username <name>
```

- The command asks for the password twice and never prints it. Use 12 to 128 characters, and do not include the username.
- The username has 3 to 64 characters: lowercase letters, digits, dot, dash or `_`. Do not use `admin` if you ran the quickstart, because its API token already uses that name.
- The command works only while there are no users. Add more people on the **Users** page (account menu, admins only) or with `rag-foundry-auth create-user`.

### 3. Start the web UI

```bash
cd apps/web
npm ci
npm run dev
```

Open the address that Vite prints (`http://localhost:5173` by default) and sign in with your username and password. An API token also works: choose **Use an API token instead**.

If your API is not on port 8000, set `API_PROXY_TARGET` (for example `http://127.0.0.1:8001`) in the shell before `npm run dev`.

### Browser tests

Run these in `apps/web` after `npm ci`. They need no Docker, models or keys.

```bash
npm run e2e        # stubbed API: main pages and the axe accessibility scan
npm run e2e:full   # sign in and ask, against a local in-memory API with fake models (needs uv)
```

On your computer, both use the Google Chrome you already have and download no browser. The `web-e2e` CI job installs Chromium instead. See [apps/web/README.md](apps/web/README.md) for details.

## Troubleshooting

- **Port 8000 is busy.** Set `API_HOST_PORT` in `.env` to a free port, then restart the stack. For the web UI, also set `API_PROXY_TARGET` (see step 3 above).
- **A model is missing.** If a model was not pulled, pull it with `docker compose exec ollama ollama pull <model>` (`gemma4:e4b` or `bge-m3`), then retry.
- **The admin token is lost.** Run `docker compose run --rm api rag-foundry-auth bootstrap` again. It creates another admin token and does not revoke the old one. Restrict database access, because anyone who can run bootstrap against the database can create an admin token. See [ADR-0030](docs/decisions/ADR-0030-authentication-and-approver-separation.md).
- **"Password sign-in is not set up here."** The API has no `RAG_FOUNDRY_JWT_SECRET`. Do step 1 of [Web UI and sign-in](#web-ui-and-sign-in), then restart the stack.
- **"name already used" when you create a user.** A user or an API token already has that name. Choose another username.
- **You forgot your password.** Another admin can reset it on the Users page. If there is no other admin, run `docker compose run --rm api rag-foundry-auth reset-password --username <name>`. You must choose a new password at the next sign-in.
- **The web UI does not accept an API token.** Paste the whole token, with its `ragf_` prefix, and check that the API is the one you started. Do not paste tokens or passwords into tickets, chats or screenshots.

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
