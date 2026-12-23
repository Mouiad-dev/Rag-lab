# RAG Foundry

Ask questions about your own files and get answers with exact sources. See every step of how the answer was made, and learn how retrieval works along the way.

RAG Foundry is an open-source, self-hosted lab for retrieval techniques: RAG, GraphRAG, CAG/KAG, caching and agentic workflows. It runs on your computer with local models and needs no paid API keys. The interface is in English and Arabic.

[Quickstart](#quickstart) · [Web UI](#web-ui-and-sign-in) · [User guide](docs/guide/USER_GUIDE.md) · [Lessons](docs/techniques/lessons/INDEX.md) · [Contributing](CONTRIBUTING.md) · [MIT License](LICENSE)

![The Ask page: five finished steps, an answer with a numbered source, and the cost](docs/images/ask.png)

> **Status: pre-release.** The app works, but no version is tagged and nothing is benchmarked yet. It is not ready for production. See [Project status](#project-status).

## See it

**Every answer shows its source.** Click a number to open the file at the cited text.

![A source opened from an answer, with the cited passage highlighted](docs/images/source.png)

**Watch the pipeline work.** The How it works page shows all 12 steps in 3D. Add a file or ask a question there, and each step shows its real numbers and time.

![The 3D pipeline: 12 steps from Upload to Evaluate, with the time each part took](docs/images/pipeline-3d.png)

**English and Arabic.** The whole interface switches language and direction.

![The Ask page in Arabic, laid out from right to left](docs/images/ask-arabic.png)

These screenshots come from the real app running with small sample files and a scripted test model, so the times and token counts are not benchmarks. The app header shows the short name, Rag-lab.

## What you can do

| Page | What it is for |
|---|---|
| **Ask** | Ask a question, follow five live steps, and open the cited sources |
| **Files** | Upload PDF, HTML, Markdown and text files, and keep their versions |
| **How it works** | See and replay the whole pipeline in 3D, and make new files searchable |
| **Cost** and **History** | See the most a question could cost before you ask, and the real cost after |
| **Accuracy** | Test search and answers against your own test set |
| **Controls** | Set limits for money, privacy, answers, search, speed and files |
| **For dev** | Compare chunking and retrieval, build pipelines, run experiments and browse all 72 techniques |

## What makes it different

- **Techniques are plugins.** The catalogue has 72 techniques, each with an honest status. You add a new one as a plugin and a catalogue entry. See the [plugin guide](docs/techniques/PLUGINS.md).
- **You choose the models.** Ollama is the default. LM Studio, vLLM, Anthropic and OpenAI-compatible APIs are optional, and you can pick a model for each stage. See the [provider guide](docs/guide/PROVIDERS.md).
- **Made for learning.** 65 of the 72 techniques have a short [lesson](docs/techniques/lessons/INDEX.md), and you can inspect every step.
- **Tech Scout.** An in-app agent suggests new techniques with citations and a cost cap. A person approves each one.

## Project status

- **Techniques:** 69 of 72 are implemented, 2 are blocked and 1 is planned. None is validated or benchmarked.
- **Versions:** 1.2.0 and 1.3.0 are in `main` but not released. Package versions still say 0.1.0.
- **Ask** uses local models only for now. One index holds at most 100 files.
- **Not tested yet:** the one-command quickstart with real models on a clean computer. The Arabic text still needs a native-speaker review.
- **Next:** release the first version, then build version 2 as the production-ready release.

The [changelog](CHANGELOG.md) lists what changed and the known limits. [PROGRESS](docs/PROGRESS.md) has every step with exact commands and results.

## Quickstart

The quickstart runs everything on your computer with local Ollama models.

### Prerequisites

- Docker with Compose v2.
- Python 3.12 for the quickstart script.
- Disk space for the two Ollama models: about 8 GB in total (chat about 6.6 GB, embeddings about 1.2 GB). Only needed with `--pull-models`.
- No paid API key and no external identity provider.

### Run it

```bash
git clone https://github.com/Mouiad-dev/Rag-lab.git rag-foundry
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

### 4. Add your files

1. Open **Ask** and follow the link to the How it works page.
2. Select **Add a file** and wait until it is read.
3. Select **Make them searchable** (admins only) if the page offers it.
4. Ask your question.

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

Open source under the MIT License. Copyright (c) 2026 Mouiad Ali. To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md).

See [LICENSE](LICENSE) for the full text and ADR-0004 in [docs/decisions/](docs/decisions/) for the decision.
