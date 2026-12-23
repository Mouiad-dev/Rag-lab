# RAG Foundry course guide, part 00: the whole app, Phase 1 and Phase 2

Source of truth for this text: the repository at `C:\Dev\import\Rag-lab`, branch `p1/toolchain-and-skeleton`, read on 2026-12-08. Every file path and line range below was checked against the working tree on that day.

Two warnings before we start:

- The P10.7 audit fixes were committed on 2026-12-08 (a68f8e8) after these notes were drafted; line numbers in `packages/core/src/rag_foundry_core/settings.py` and `apps/worker/src/rag_foundry_worker/main.py` may be off by a few lines.
- Status words matter in this project. "Implemented" means code and tests exist. "Validated" or "benchmarked" means much more, and today no technique is validated or benchmarked (`docs/PROGRESS.md`, "Current state"). Phase 2 is still marked `in_progress` in `docs/PROGRESS.md` because the live paid Anthropic run of the P2.5 contract suite has not been done.

---

## Part 0: The whole app A to Z

### 0.1 What the product is

RAG Foundry is a lab and workspace for retrieval and knowledge techniques: classic RAG, hybrid search, reranking, GraphRAG, RAPTOR trees, CAG and KAG, caches, agent workflows and more. It is described in `docs/architecture/SUMMARY.md` ("What it is").

The idea is simple:

1. You upload your own documents.
2. You try different techniques on them (different chunkers, retrievers, rerankers, workflows).
3. You inspect every step in between: chunks, scores, evidence, citations, costs.
4. You ask questions and get answers that cite the exact source text, or the system says "I don't know" (it abstains).

Every technique is listed in a catalogue: `config/techniques.json` holds 72 entries (C01 to C21 for chunking and representation, R01 to R51 for retrieval, context, workflows, graphs, caches and more). On 2026-12-08, 69 entries were `implemented`, 2 `blocked` (R40, R46) and 1 `planned` (C11). None is `validated` (`docs/PROGRESS.md`, "Current state").

Who uses it:

- **Learners and engineers** who want to see how a technique really behaves on their data.
- **Teams** who want a cited question-answering workspace that can run fully local (Ollama, zero paid keys).
- **Consumer products** (for example a sibling project called book2video) can use it only through versioned public contracts. RAG Foundry must build, start and test without any consumer (ADR-0008, enforced by `tests/repo/test_independence.py`).

The UI is bilingual: Arabic (right-to-left) and English (left-to-right). Repository docs and code are in English.

### 0.2 The end-to-end flow in stages

Each stage names the package that owns it. "Owns" means the behavior lives there; the API and worker only wire it together.

| # | Stage | What happens | Owner |
|---|---|---|---|
| 1 | Authenticate and scope | A bearer token (or OIDC, or explicit dev mode) gives a tenant and a list of projects. Every request turns into a `Scope(tenant_id, project_id)`. | `apps/api` (`auth.py`, `tokens.py`, `oidc.py`), `packages/domain` (`Scope`) |
| 2 | Upload (intake) | Size and type limits, SHA-256 hash, de-duplication, immutable document version, bytes in a local object store. | `packages/ingestion` (`intake.py`), `packages/storage` (`local_store.py`) |
| 3 | Extract | Text from txt, Markdown, HTML (selectolax), PDF text layer (pypdfium2). Runs as a worker job. | `packages/ingestion` (`extract/`, `extraction.py`), `packages/jobs` |
| 4 | Normalize | Arabic and English normalization with offset maps back to the original Unicode code points. | `packages/ingestion` (`normalize.py`, `offsets` in domain) |
| 5 | Anchors | Stable source anchors: code-point ranges, page index, page regions, with an honest precision label. | `packages/contracts` (`source.py`), `packages/ingestion` (`anchors.py`, `anchor_service.py`) |
| 6 | Chunk | One of many chunker plugins (C01 to C21). | `packages/chunking` |
| 7 | Embed and index | Embeddings through the provider ports, stored in PostgreSQL with pgvector. An index version is immutable. | `packages/indexing`, `packages/providers`, `packages/storage` |
| 8 | Retrieve | Dense, lexical, hybrid, fusion, graph, tree, KAG and more, as retriever plugins. | `packages/indexing` (`retrievers.py`, `hybrid.py`, `fusion.py`, ...) |
| 9 | Rerank | Cross-encoder (local) or LLM reranker through the `Reranker` port. A reranker cannot add candidates. | `packages/indexing` (`rerank.py`, `cross_encoder_rerank.py`, `llm_rerank.py`) |
| 10 | Pack context | Order, compress and pack evidence into the model window. | `packages/indexing` (`packing.py`, `compression.py`), `packages/answering` (`gate.py`) |
| 11 | Generate with citations | Build a grounded prompt with markers like `[S1]`, call the chat model. | `packages/answering` (`service.py`, `prompt.py`) |
| 12 | Validate | Check every citation marker, resolve anchors, abstain on any failure. | `packages/answering` (`citations.py`, `claims.py`) |
| 13 | Evaluate | Frozen experiments, dataset splits, retrieval metrics, judges, cost and latency. | `packages/evaluation` |
| 14 | Agents and workflows | Bounded LangGraph workflows (CRAG, Self-RAG adaptation, agentic, multi-hop, multi-agent, SQL, web fallback). | `packages/workflows`, `packages/answering`, `packages/tools` |
| 15 | Durable jobs | Postgres job queue (default) or Temporal, retries, cancel, cron schedules, one sandbox per run. | `packages/jobs`, `apps/worker`, `packages/sandbox` |
| 16 | Tech Scout | Weekly job that searches for new techniques and writes `proposed` entries only; a human approves. | `packages/scout`, `apps/worker` |
| 17 | Caches | Exact and semantic response caches, prefix KV caching, CAG; hits are revalidated. | `packages/cache` |
| 18 | UI | React web app: documents, chunking playground, retrieval playground, pipeline builder, assistant chat (SSE), tasks and approvals, experiments, catalogue, Scout review. | `apps/web` |

The fast question path, as SUMMARY.md says: "auth → scope + index version → validate config → retrieve → (rerank/compress) → pack → generate → check citations → stream + persist".

```mermaid
flowchart LR
  U[User or web app] -->|Bearer token| A[apps/api FastAPI]
  A -->|scope| D[(PostgreSQL + pgvector)]
  A -->|upload bytes| OS[(Local object store)]
  A -->|enqueue job| J[jobs table]
  J --> W[apps/worker]
  W --> EX[Extract + normalize<br/>packages/ingestion]
  EX --> AN[Source anchors<br/>packages/contracts]
  AN --> CH[Chunk plugins<br/>packages/chunking]
  CH --> EM[Embed via ports<br/>packages/providers]
  EM --> IX[Index version<br/>packages/indexing]
  IX --> D
  A -->|POST /runs| R[Retrieve<br/>packages/indexing]
  R --> RR[Rerank]
  RR --> P[Gate and pack]
  P --> G[Generate with markers<br/>packages/answering]
  G --> V[Check and resolve citations]
  V -->|answered or abstained| U
  W --> SC[Tech Scout<br/>packages/scout]
  SC -->|proposed only| D
  EV[packages/evaluation] -.reads.-> D
```

### 0.3 Architecture: packages and the direction of dependencies

The shape is a **modular monolith plus one worker** (SUMMARY.md, "Shape"). There is one API process and one worker process. There are no microservices "until a measured need".

Inside, the code follows **ports and adapters** (also called hexagonal or clean architecture):

- A **port** is an interface that the core code calls. Example: `ChatModel` in `packages/providers/src/rag_foundry_providers/ports.py:27-39`.
- An **adapter** is a concrete implementation behind the port. Example: `OllamaChatModel` in `packages/providers/src/rag_foundry_providers/adapters/ollama.py:264`.
- The core never imports a vendor SDK. A repo test enforces this (`tests/repo/test_no_vendor_sdk.py:102`, `test_vendor_sdks_only_in_adapters`).

The workspace has 19 members, listed in the root `pyproject.toml:4-5`: 17 packages and 2 apps (`apps/api`, `apps/worker`). The web app (`apps/web`) is a separate npm project.

Dependency direction, read from each member's `pyproject.toml` `dependencies` list:

- **Leaves (depend only on pydantic):** `core` (also pydantic-settings), `contracts`, `domain`, `techniques`.
- **Next ring:** `providers` (domain), `ingestion` (contracts, domain), `sandbox` (domain), `storage` (domain; plus SQLAlchemy, Alembic and psycopg in the `[sql]` extra).
- **Technique rings:** `chunking` (techniques, providers, domain), `indexing` (domain, contracts, chunking, ingestion, providers, techniques), `cache`, `evaluation`, `scout`, `workflows` (domain, providers, LangGraph), `tools`, `jobs` (domain, sandbox).
- **Orchestration:** `answering` (chunking, contracts, domain, ingestion, indexing, providers, techniques, tools, workflows).
- **Composition roots (outermost):** `apps/api` and `apps/worker`. Only these pick concrete adapters.

```mermaid
flowchart TD
  subgraph apps[Composition roots]
    API[apps/api]
    WRK[apps/worker]
    WEB[apps/web React]
  end
  ANS[answering]
  IDX[indexing]
  CHK[chunking]
  ING[ingestion]
  WF[workflows]
  TL[tools]
  EVL[evaluation]
  CA[cache]
  SCT[scout]
  JB[jobs]
  SB[sandbox]
  STO[storage sql]
  PRV[providers]
  TEC[techniques]
  CON[contracts]
  DOM[domain]
  CORE[core settings]
  WEB -->|HTTP + SSE, typed from OpenAPI| API
  API --> ANS & IDX & CHK & ING & STO & JB & TEC & CORE & CON
  WRK --> ANS & IDX & CHK & ING & STO & JB & SCT & EVL & TEC & CORE
  ANS --> IDX & WF & TL & CHK & ING & PRV & TEC & CON & DOM
  IDX --> CHK & ING & PRV & TEC & CON & DOM
  CHK --> TEC & PRV & DOM
  WF --> PRV & DOM
  CA --> ING & PRV & TEC & CON & DOM
  EVL --> PRV & TEC & DOM
  SCT --> PRV & TEC & DOM
  JB --> SB & DOM
  STO --> DOM
  STO -.sql extra.-> SCT & JB
  ING --> CON & DOM
  PRV --> DOM
  SB --> DOM
  TL --> DOM
```

Three AST tests guard the layering (`tests/repo/test_layering.py`): only `apps/api/.../container.py` may import `rag_foundry_storage` (`test_api_storage_import_is_confined_to_container`, line 20), the API never imports SQLAlchemy (line 28), and the SQL tool may use only SQLAlchemy Core expressions.

#### Composition roots

**API.** `apps/api/src/rag_foundry_api/main.py:45-96` is the app factory `create_app`. It:

1. Loads strict settings (`load_settings()`, line 46) and optional runtime settings (lines 47-49).
2. Defines a FastAPI `lifespan` (lines 51-63) that opens the container and builds the authenticator chain (token authenticator plus optional OIDC). An empty chain fails closed with `auth_not_configured`.
3. Adds the upload size limit middleware and an SSE disconnect guard (lines 72-73).
4. Registers about 17 route groups (lines 74-90) and `/health` (lines 92-94).
5. `run()` (lines 99-103) starts uvicorn. On Windows it forces the selector event loop because async psycopg cannot run on the Proactor loop (comment at line 101).

`apps/api/src/rag_foundry_api/container.py:151-245` (`open_container`) is the real composition root. It loads the technique catalogue and registers built-in plugins (lines 50-74), loads the providers config file if set (lines 77-84), checks for a local reranker (lines 87-124), and, when `database_url` is set, builds the SQL database, object store, `IntakeService`, `AnchorService`, `LocalRunner`, Scout store, job queue, extraction service, page-set service and the `RunHub` (lines 183-243). Without a database URL it still yields a container, but with `None` services, so storage routes answer 503 `storage_unavailable`. The engine is disposed in `finally` (line 245).

**Worker.** `apps/worker/src/rag_foundry_worker/main.py` builds a `JobRegistry` with handlers for extraction, PDF page sets and (when a Scout config is set) `scout.run` (lines 122-153). `_create_engine` (lines 78-103) chooses `PostgresJobEngine` or the Temporal adapter from `settings.job_engine`, and passes an optional per-run Docker sandbox. `main()` (lines 181-226) has three modes: `--once` (load settings and exit), `--check-heartbeat PATH` (exit 0 only if the heartbeat file is fresh, used by the compose health check, lines 204-206) and the normal serve loop.

#### Request lifecycle of `POST /runs`

Route: `POST /api/v1/projects/{project_id}/runs`, registered at `apps/api/src/rag_foundry_api/runs.py:18-19`. A streaming twin is `POST .../runs:stream` plus `GET .../runs/{run_id}/events` (SSE) and `POST .../runs/{run_id}/cancel` (`run_stream.py:169-184`).

Step by step:

1. **Validate the body.** FastAPI parses `RunRequest` (`packages/contracts/src/rag_foundry_contracts/runs.py:37-55`): `question` (not blank), `technique_id` (default `R02`), `index_version_id`, `k`, `min_score`, and a `contract_version` that must be `1.x`.
2. **Authenticate.** `get_auth_context` (`apps/api/src/rag_foundry_api/auth.py:74-105`) reads the bearer header, rate-limits failures (429 with `Retry-After`), and tries each authenticator. Failure is 401 with `WWW-Authenticate`.
3. **Scope.** `auth.scope_for(project_id)` (`auth.py:31-35`) returns `Scope(tenant_id, project_id)` or raises the same not-found error for an unknown project and for a project of another tenant. So you cannot even learn that another project exists.
4. **Dispatch.** `create_run` (`runs.py:11-15`) calls `LocalRunner.run(scope, body, actor=...)`.
5. **Concurrency slot.** `LocalRunner.reserve` (`packages/answering/src/rag_foundry_answering/runner.py:108-113`) refuses with `too_many_runs` when the shared limit is full.
6. **Technique check.** `_check_request` (lines 115-124): this route supports only `R01` (no retrieval) and `R02` (dense). R02 needs an index version; R01 must not have one.
7. **Read pinned state.** In one read-only unit of work (lines 160-170): the index version must be `READY`; the runtime settings snapshot for the scope is taken; the active `grounded` and `ungrounded` prompt templates are loaded and validated.
8. **Build the model chain.** A fresh `UsageLedger` and `RunBudget(Decimal("0"), max_calls=2 * max_attempts)` (lines 174-177). The model factory builds `Resilient(Budgeted(Recording(adapter)))` for chat and embeddings (lines 47-67). If either model is not local, the run stops with `non_local_model` (lines 179-180). So `POST /runs` today is local-Ollama only, with a zero-dollar budget.
9. **Retriever.** `NoRetrieval` or `DenseRetriever` bound to the scope and index version (lines 191-200). An abstention threshold (`min_score`) is required for dense runs (lines 181-190).
10. **Answer under a deadline.** `asyncio.timeout(snap.run.deadline_s)` (line 202) around `AnswerService.answer` (`service.py:89`). Inside: retrieve (line 111), pin everything that shaped the answer in `RunPins` (lines 124-139: technique, index version, embedding key, chat profile and model, prompt id and hash, `k`, `min_score`, settings hash), apply the score gate (line 205), build evidence with anchors (lines 224-240), generate a grounded answer with `[S1]`-style markers (lines 253-261), check markers (lines 264-280) and resolve every cited anchor; any non-exact resolution abstains with `citation_unresolved` (lines 297-307).
11. **Respond.** A `RunResponse` with status `answered`, `abstained` (with a reason) or `ungrounded` (R01), evidence, citations, pins and usage. Logs hold only codes and ids, never the question or answer text (`runner.py:226-238`).
12. **Release the slot** in `finally` (line 240).

### 0.4 Tech stack

Versions come from `uv.lock` and `apps/web/package.json`. "Why" is taken from ADRs and code comments, not guessed.

| Technology | Version (locked) | What it is | Why here | Where used |
|---|---|---|---|---|
| Python | 3.12 (`python:3.12.16-slim-trixie` image) | Language | Modern typing, `asyncio.timeout`, `StrEnum` | everywhere; `target-version = "py312"` in `pyproject.toml` |
| uv | >= 0.7.9 required, 0.13.6 in CI and Docker | Package and workspace manager | One lockfile for 19 members, fast reproducible `uv sync --locked` | `pyproject.toml:1-5`, `Dockerfile:2`, `.github/workflows/ci.yml:27-29` |
| FastAPI + Starlette + uvicorn | 0.162.0, 1.10.0, 0.54.0 | Async web framework and ASGI server | Typed routes from Pydantic models, OpenAPI export for the web client | `apps/api` |
| Pydantic v2 + pydantic-settings | 2.14.2, 2.16.2 | Data validation | Strict, frozen models with `extra="forbid"` everywhere (configs, contracts, profiles) | all packages |
| SQLAlchemy 2 (async) + Alembic | 2.1.6, 1.20.0 | DB toolkit and migrations | ADR-0015: engine per process, Unit of Work per operation, session-bound repositories; migrations are raw SQL | `packages/storage/src/rag_foundry_storage/sql/` |
| psycopg 3 | 3.3.6 | PostgreSQL driver | Async support; settings accept only `postgresql+psycopg://` (`settings.py:183-184`) | storage, tools |
| PostgreSQL 18 + pgvector 0.8.7 | image `pgvector/pgvector:0.8.7-pg18-trixie` | Database plus vector type and `<=>` cosine distance | One store for metadata, vectors, FTS, jobs | `compose.yaml:11`; migration 0003 `CREATE EXTENSION vector`; queries use `embedding <=> CAST(:q AS vector)` in `index_repository.py:1224`. No pgvector Python package is used. |
| httpx | 0.28.1 | HTTP client | All model adapters are direct httpx (no vendor SDKs, no LiteLLM, ADR-0001) | `packages/providers/.../adapters/` |
| Ollama | image 0.40.13 (native 0.40.14 in the last live run) | Local model server | Zero-key default; `gemma4:e4b` chat and `bge-m3` embeddings | compose profile `ollama`, `OllamaChatModel` |
| Anthropic Messages API | `anthropic-version: 2026-10-21` | Paid chat provider | Default paid provider (decided 2026-10-26); Haiku 5.5 and Sonnet 5.5 profiles | `adapters/anthropic.py`, `adapters/_anthropic_http.py` |
| OpenAI-compatible HTTP | n/a | Common API shape | One adapter covers LM Studio, vLLM, Moonshot/Kimi, OpenAI | `adapters/openai_compat.py` |
| llama.cpp server | n/a | Local server with raw completion and logprobs | Used for the Self-RAG adaptation (R31) via `RawCompletionModel`; extra `[llamacpp]` | `adapters/llamacpp.py` (not in the default adapter registry) |
| sentence-transformers + torch (CPU) | 6.2.0, 2.15.0 | Local ML models | Cross-encoder rerank (R19), learned sparse (R05), per-token vectors (C20, R45), visual pages (R41); optional extras, CPU wheels from the pytorch-cpu index | `packages/providers/pyproject.toml:22-28`, root `pyproject.toml` `[[tool.uv.index]]` |
| LangGraph | 1.2.24 (+ checkpoint 4.3.2, sqlite saver 3.1.3) | Graph runtime for AI workflows | Bounded workflows with budgets and checkpoints (ADR-0023) | `packages/workflows/src/rag_foundry_workflows/runner.py` |
| Temporal (`temporalio`) | 1.37.0, optional | Durable workflow engine | Alternative job engine (ADR-0005); Postgres is default | `apps/worker` extra `temporal` |
| MCP SDK | 1.30.0, optional | Model Context Protocol | MCP adapter for tools (P8.3) | `packages/tools` extra `mcp` |
| selectolax, pypdfium2 | 1.0.1, 5.14.0 | HTML parser, PDF library | Extraction of HTML and PDF text layer and geometry | `packages/ingestion` extras `html`, `pdf` |
| SearXNG | pinned image, compose profile `web` | Meta search engine | Opt-in web fallback (R44) without a paid search API | `compose.yaml:159-170`, `adapters/searxng.py` |
| LangSmith | 0.16.2 (comes with LangGraph) | Tracing library | The workflow runner imports `tracing_context` | `workflows/runner.py:24` |
| OpenTelemetry | `opentelemetry-api` 1.45.2 is in the lock | Tracing standard | ADR-0006 chose OTel as default; no direct import found in `packages/` or `apps/` code on 2026-12-08 | lockfile only |
| Docker + Docker Compose | Engine 29.8.2 used locally | Containers | One-command local stack; per-run sandbox backend `docker` | `Dockerfile`, `compose.yaml`, `packages/sandbox` |
| GitHub Actions | actions pinned by SHA | CI | Lint, tests on Linux and Windows, DB, security, secrets, audit, web, image, quickstart smoke | `.github/workflows/ci.yml` |
| ruff, pytest | 0.17.3, 9.2.0 | Lint/format, tests | Strict markers `live`, `db`, `security` | `pyproject.toml` |
| detect-secrets, gitleaks, pip-audit | 1.5.0, 8.30.1, 2.10.1 | Security scanners | Secret scan of tree and history, dependency audit | `ci.yml:126-179` |
| React | 19.3.1 | UI library | Web UI (Phase 9) | `apps/web` |
| Vite | 8.3.8 | Build tool and dev server | Fast TypeScript build | `apps/web` |
| TypeScript | 6.0.3 | Typed JavaScript | Type-checked UI and API client | `apps/web` |
| TanStack Query / Router | 5.108.1 / 1.170.46 | Server-state cache / typed router | Data fetching and routes | `apps/web/src/router.tsx` |
| i18next + react-i18next | 27.2.2 / 18.0.3 | Translations | Arabic RTL and English LTR | `apps/web/src/i18n/` |
| openapi-typescript + openapi-fetch | 7.13.0 / 0.17.0 | Typed client from OpenAPI | `apps/api/openapi.json` → `src/api/schema.d.ts`; CI checks it is current (`npm run check:api`) | `apps/web/src/api/` |
| Vitest, ESLint, Prettier | 5.1.1, 10.15.0, 3.10.1 | Web test, lint, format | Web CI job | `ci.yml:181-202` |

### 0.5 Database: every table

All schema changes are Alembic migrations written as raw SQL in `packages/storage/src/rag_foundry_storage/sql/migrations/versions/`. There are 23 migrations and 43 application tables (plus Alembic's own `alembic_version`). LangGraph checkpoint tables are managed by LangGraph, not by these migrations (rule in `.claude/rules/10-architecture.md`).

Two ideas run through the whole schema:

**Tenant and project scope columns.** Almost every table carries `tenant_id` and `project_id`. Foreign keys are *composite*: they include the scope columns, for example `FOREIGN KEY (tenant_id, project_id, index_version_id, extraction_view_id) REFERENCES index_version_views (...)` in migration 0003. So the database itself refuses a row that points to a parent in another tenant or project. A trigger also makes the scope of a document immutable (`documents_reject_scope_change`, `0001_document_intake.py:77-86`). Scope always comes from the authenticated context, never from a request body (`Scope` docstring, `packages/domain/src/rag_foundry_domain/documents.py:40-45`).

**Immutable versions.** Rows that define what an answer was based on never change after insert. Triggers raise `integrity_constraint_violation` on `UPDATE`: `document_versions_no_update` (0001), `extraction_views_no_update` (0002), `chunks_no_update` and `index_version_views_no_update` (0003), immutable prompt templates and activations (0004, also blocks `DELETE` and `TRUNCATE`), append-only settings overrides (0005), append-only `job_events` (0015), `pdf_page_sets_no_update` (0023), and `*_no_update` on every graph, tree and cache table. The only allowed change on `index_versions` is the one-way transition `building → ready | failed` (trigger `index_versions_transition`, `0003_minimal_index.py:73-81`). Another trigger checks on every chunk insert that the index is still `building` and that the vector dimension matches `embedding_dim` (`chunks_validate_insert`, lines 59-68). This is how the "rebuild rule" is enforced: a new chunker or embedding model means a new index version, never an edit.

| Table | Migration (file:line) | Phase | Purpose | Key columns |
|---|---|---|---|---|
| `tenants` | 0001:15 | P3.1 | Tenant root | `id` |
| `projects` | 0001:20 | P3.1 | Project inside a tenant | `id`, `tenant_id`; unique `(tenant_id, id)` |
| `documents` | 0001:28 | P3.1 | A logical document | `id`, scope, `display_name` |
| `document_versions` | 0001:40 | P3.1 | Immutable uploaded bytes | `document_id`, `version_number`, `sha256` (unique per document = dedup), `size_bytes`, `media_type`, `object_key` |
| `extraction_views` | 0002:17 | P3.2 | Immutable extracted, normalized text of a version | `document_version_id`, `extractor`, `extractor_version`, `canonical_sha256`, `char_count`, `payload_key`, `warnings` |
| `index_versions` | 0003:20 | P3.4 | One immutable index build | `chunker_id`, `chunker_config_sha256`, `embedding_profile_id`, `embedding_provider`, `embedding_model`, `embedding_dim`, `embedding_key`, `corpus_sha256`, `state` |
| `index_version_views` | 0003:38 | P3.4 | Which extraction views an index covers | `index_version_id`, `extraction_view_id` |
| `chunks` | 0003:45 | P3.4 (+0007 P4.5, +0008 P5.1) | Chunk text, span and vector | `ordinal`, `start_cp`, `end_cp`, `block_ids`, `text`, `text_sha256`, `embedding vector`; later `parent_start_cp/parent_end_cp`, generated `fts_simple tsvector` |
| `prompt_templates` | 0004:24 | P3.6 | Immutable prompt templates | `family`, `version`, `purpose`, `system_text`, `content_sha256` |
| `prompt_activations` | 0004:35 | P3.6 (+0006 seeds P4.4) | Append-only history of the active template per purpose | `seq`, `purpose`, `template_id`, `activated_by` |
| `runtime_setting_overrides` | 0005:32 | P3.6 | Append-only global/tenant/project setting overrides | `level`, scope, `key`, `value_json`, `version` |
| `chunk_sparse_vectors` | 0009:15 | P5.1 | Learned sparse terms per chunk (R05) | `chunk_id`, `encoder_key`, `terms`, `weights` |
| `representation_sets` | 0010:13 | P6.2 | A set of synthetic representations (R23/R24) | `index_version_id`, `representation_key`, `technique_id`, `generator_json` |
| `chunk_representations` | 0010:24 | P6.2 | Summary/question/context text per chunk, with its own vector | `chunk_id`, `kind`, `ordinal`, `text`, `embedding` |
| `entity_graphs` | 0011:21 | P7.2 | GraphRAG graph header (R38/R39) | `graph_key`, `technique_id`, `generator_json` |
| `graph_entities` | 0011:33 | P7.2 | Entities | `entity_id` (`ent_...`), `name`, `type` |
| `graph_relations` | 0011:42 | P7.2 | Relations between entities | `relation_id`, source, target, `label` |
| `graph_spans` | 0011:55 | P7.2 | Source quotes for entities and relations | `owner_kind`, `chunk_id`, `start_cp`, `end_cp`, `quote` (length must equal span) |
| `summary_trees` | 0012:22 | P7.3 | RAPTOR tree header (R37) | `tree_key`, `embedding_dim` |
| `tree_nodes` | 0012:35 | P7.3 | Leaf and summary nodes | `node_id`, `level`, `kind`, `synthetic`, `chunk_id` |
| `tree_edges` | 0012:57 | P7.3 | Parent-child links | `parent_id`, `child_id`, `position` |
| `knowledge_graphs` | 0013:23 | P7.3 | KAG graph header (R48) | `kg_key`, `schema_json`, `schema_sha256` |
| `kg_entities` | 0013:37 | P7.3 | KAG entities | `entity_id` (`ken_...`), `name` |
| `kg_facts` | 0013:45 | P7.3 | Subject-predicate-object facts | `fact_id`, `object_id` or `literal_text` |
| `kg_spans` | 0013:60 | P7.3 | Source quotes for KAG entities and facts | `owner_kind`, `chunk_id`, span, `quote` |
| `response_cache_entries` | 0014:19 | P7.4 | Exact and semantic response cache (R50/R51) | `key`, `partition`, `response_json`, `features_json`, `expires_at`, optional question vector |
| `response_cache_sources` | 0014:43 | P7.4 | Which document versions a cached answer used (for revalidation) | `key`, `document_version_id`, `ordinal` |
| `jobs` | 0015:13 | P8.4 | Durable job queue | `job_type`, `payload_json`, `status`, `attempt`, `max_attempts`, `idempotency_key`, `run_at`, `lease_owner`, `lease_expires_at`, `cancel_requested`, `sandbox_ref_json` |
| `job_events` | 0015:45 | P8.4 | Append-only job event log | `job_id`, `seq`, `kind`, `code` |
| `job_schedules` | 0015:62 | P8.4 (+0022 unique, P10.6) | Cron schedules | `job_type`, `cron`, `next_fire_at`, `enabled`; one per (tenant, project, job type) |
| `scout_runs` | 0016:13 | P8.5 | Scout run record | `run_id`, `dry_run`, `status`, `stop_reason`, `usage_json`, `report_json`, `report_md` |
| `scout_findings` | 0016:25 | P8.5 (+0017 `off_topic`, P8.6) | Fetched candidate items | `finding_id`, `outcome`, `finding_keys` |
| `scout_proposals` | 0016:36 | P8.5 | `proposed` catalogue entries awaiting a human | `proposal_id` (`SP-...`), `entry_json`, `status`, `decided_by`, `decision_reason` |
| `scout_seen_keys` | 0016:51 | P8.5 | De-dup memory | `key`, `finding_id`, `rejected` |
| `saved_pipelines` | 0018:13 | P9.3 | Named retrieval pipelines | `name` (unique while not deleted), `latest_revision`, `deleted_at` |
| `saved_pipeline_revisions` | 0018:27 | P9.3 | Immutable pipeline revisions | `revision`, `spec_json`, `spec_sha256` |
| `run_events` | 0019:14 | P9.4 | Persisted SSE events for replay | `run_id`, `seq`, `type`, `data_json` |
| `approval_requests` | 0019:22 | P9.4 | Approvals bound to canonical args | `source_id`, `args_json`, `args_sha256`, `status`, `expires_at`, `decided_by` |
| `experiment_runs` | 0020:14 | P9.5 | Stored experiment results | `run_id`, `code_version`, `results_json`, `results_sha256` |
| `api_tokens` | 0021:15 | P10.1b | Bearer tokens, digest only | `public_id`, `sha256`, `actor_id`, `project_ids`, `role`, `expires_at`, `revoked_at` |
| `auth_audit` | 0021:33 | P10.1b | Audit of token and policy actions | `action`, `actor`, `at` |
| `project_auth_policies` | 0021:43 | P10.1b | Per-project self-approval override | scope, `updated_by` |
| `pdf_page_sets` | 0023:16 | P9.2b | Immutable rendered PDF page sets per view | `extraction_view_id`, `geometry_scheme`, `page_count`, `manifest_key`, `manifest_sha256` |

Large blobs (uploaded bytes, extraction payloads, page images) live in the object store; the tables hold keys and hashes (`object_key`, `payload_key`, `manifest_key`).

---

## Phase 1: Foundation, tooling and CI

### Goal

Make the repository reproducible and safe to build on, before any RAG feature exists. In the roadmap's words (`docs/plan/ROADMAP.md`, Phase 1): a reproducible toolchain, a modular skeleton, a local stack, continuous integration, and the first contracts plus the technique plugin contract. Phase 1 is `done` in `docs/PROGRESS.md` (steps table, lines 55-59).

### The flow

1. P1.1: pin the toolchain (uv workspace, lockfile, ruff, pytest, one task runner).
2. P1.2: a skeleton API with `/health`, a worker entrypoint, and strict settings.
3. P1.3: a Docker image and a compose stack (Postgres+pgvector, API, worker, optional Ollama) that runs with zero keys.
4. P1.4: GitHub Actions on Linux and Windows; a broken catalogue fails CI.
5. P1.5: the first public contract (source anchors), the independence ADR, bilingual fixtures, and the catalogue loader plus plugin registry v0.

```mermaid
flowchart LR
  A[P1.1 uv workspace<br/>uv.lock, ruff, pytest<br/>scripts/tasks.py] --> B[P1.2 core Settings<br/>API /health, worker --once]
  B --> C[P1.3 Dockerfile + compose<br/>db, api, worker, ollama profile]
  C --> D[P1.4 CI<br/>ubuntu + windows + image]
  D --> E[P1.5 contracts SourceAnchor v1<br/>catalogue loader + registry v0]
  E --> F[Phase 2 providers]
```

### P1.1 Reproducible toolchain

**What was built.** A uv workspace in the root `pyproject.toml`. It requires uv >= 0.7.9 (line 2), lists every member (lines 4-5), maps each `rag-foundry-*` name to the workspace (lines 7-26), and defines the dev group (pytest, ruff, detect-secrets, pip-audit and every member with the extras tests need). Ruff targets Python 3.12 with line length 120 and rules `E, F, W, I, UP, B`. Pytest uses `--import-mode=importlib` and `--strict-markers`, with three declared markers: `live`, `db` and `security`. With strict markers, a typo in a marker name is an error instead of a silently skipped test.

**The task runner.** `scripts/tasks.py` is standard library only, so it works on Windows without `make` (docstring, lines 1-8). `GROUPS` (lines 19-43) defines:

- `repo`: `verify_package.py`, `build_flow.py --check`, `export_openapi.py --check`, `check_links.py`, `build_lesson_index.py --check`.
- `lint`: `ruff check .` and `ruff format --check .`.
- `test`: `pytest`.
- `security`, `secrets`, `history`, `audit` (added in P10.1).

`check` runs `repo`, then `lint`, then `test`, and stops at the first failure (lines 67-72). Commands run as argument lists with no shell (line 48), which avoids quoting bugs and shell injection.

**What is stored.** `uv.lock` (the single lockfile) and the tool config in `pyproject.toml`.

**Tests and evidence.** History in `docs/PROGRESS.md` (2026-11-01, P1.1-01): `uv sync --locked` exit 0; 22 tests passed; ruff clean; `verify_package.py` PASS. P1.1 closed only when CI ran on clean clones on both `ubuntu-latest` and `windows-latest` (run 41307162676, PROGRESS line 55).

**Limits.** None open.

### P1.2 Modular skeleton

**What was built.** `packages/core` with `Settings` and `load_settings()`, a FastAPI app with `/health`, and the worker entrypoint.

**How settings work.** `packages/core/src/rag_foundry_core/settings.py`:

```python
class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RAG_FOUNDRY_",
        env_file=None,
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
    )
```
(lines 28-36, comment line omitted)

- `env_prefix="RAG_FOUNDRY_"`: every variable is `RAG_FOUNDRY_<FIELD>`.
- `env_file=None`: no `.env` is read unless you pass one explicitly.
- `extra="forbid"`: unknown init keys and unknown keys in an env file are errors.
- `frozen=True`: settings cannot change after load.
- `hide_input_in_errors=True`: Pydantic would otherwise print the rejected value; a database URL could carry a password.

Pydantic ignores unknown *process* environment variables. So `load_settings()` (lines 233-250) adds its own check: it builds the set of valid names (prefix plus field names, plus alias names such as `GITHUB_TOKEN`), and raises `ValueError` listing only unknown *names*, never values (lines 246-249). This is the P1.2 "done when": "unknown config keys are rejected by a test". The tests are `test_unknown_init_key_rejected`, `test_unknown_process_env_key_rejected` and `test_unknown_env_file_key_rejected` in `tests/core/test_settings.py:36-54`.

The file grew in later phases. Secrets are `SecretStr` with no default (`database_url` line 69, `github_token` lines 72-75). Validators reject whitespace and control characters and never echo the input (`_validate_database_url`, lines 174-192; `_validate_ollama_base_url`, lines 194-212, which also refuses user info, query and fragment). Model validators enforce cross-field rules, for example `auth_mode="dev"` is refused when `environment="prod"` (lines 97-101).

**API and worker.** The first API was just `create_app` with `/health` returning `{"status": "ok", "version": ...}` (today `main.py:92-94`). The worker had `--once`. Review note carried forward from P1.2: services must call `load_settings()`, not `Settings()`, so the process-env check is never skipped (PROGRESS history, 2026-11-01, P1.2-01).

**Tests.** `tasks.py check` 35 passed on Windows 11 (PROGRESS line 56). API tests ran the server in a subprocess with urllib, because httpx was not yet approved as a dependency.

### P1.3 Local stack

**What was built.** A multi-stage `Dockerfile`, `compose.yaml` and `.env.example` with placeholders only.

**Dockerfile** (`Dockerfile`, 70 lines):

- Base images pinned by tag *and* sha256 digest (lines 2, 4, 48).
- A dependency layer that copies only manifests and `uv.lock`, then `uv sync --locked --no-dev --all-packages --no-install-workspace` (lines 16-37). This layer stays cached until dependencies change.
- A project layer that installs members non-editable (lines 39-46) and deletes uv's timestamped `uv_cache.json` so builds are reproducible (comment lines 42-43). `SOURCE_DATE_EPOCH` gives reproducible bytecode (lines 6-10).
- Runtime stage: a non-root user `10001` with no shell (lines 56-57, 68), the catalogue copied read-only (line 62), OCI labels including the license (lines 52-55).

**compose.yaml** (175 lines):

- `db` (lines 10-26): pgvector image pinned by digest, password required (`${POSTGRES_PASSWORD:?...}` fails fast when missing), not published to the host.
- `migrate` (lines 28-44): runs `rag-foundry-migrate` once; `api` and `worker` wait for it to complete successfully (added after P1.3, when migrations appeared).
- `api` (lines 46-89): port published on `127.0.0.1` only (line 65), health check via urllib on `/health`, `read_only: true`, `cap_drop: ALL`, `no-new-privileges`, a size-capped `/tmp` tmpfs.
- `worker` (lines 91-121): same hardening; health check is `rag-foundry-worker --check-heartbeat /tmp/worker.heartbeat` (line 104). The heartbeat counts as stale after `3 * worker_poll_seconds + 5` seconds, and a file time in the future also counts as stale (`main.py:49-55`, `204-206`).
- Optional profiles: `test` (throwaway `testdb` on port 55432), `ollama` (lines 145-157), `web` (SearXNG, lines 159-170).

**What is stored.** Named volumes `pgdata`, `objects`, `ollama-models` (lines 172-175).

**Evidence.** `docker compose up -d --build --wait` gave healthy `api`, `db`, `worker` on Windows 11 with zero API keys; `/health` returned `{"status":"ok","version":"0.0.0"}`; pgvector `default_version` 0.8.7 (PROGRESS history, P1.3-04). The image was 203 MB.

**Limits.** The `ollama` profile was not run in P1.3 (not approved at the time).

### P1.4 Continuous integration

**What was built.** `.github/workflows/ci.yml`, plus a catalogue validation test.

The P1.4 version had two jobs: `check` (ubuntu and windows: `uv sync --locked`, `tasks.py check`, compose config validation on Linux) and `image` (build, start, `/health`, tear down). Today the file has nine jobs, because later phases added more:

| Job | Lines | What it proves |
|---|---|---|
| `check` | 16-39 | Install and all repo checks, lint and tests on Linux and Windows |
| `db-tests` | 41-72 | `pytest -m db` against a real pgvector service |
| `security-tests` | 74-105 | `pytest -m "security and not live"` with a DB (P10.1) |
| `security-tests-windows` | 107-124 | Same on Windows (DB tests skip there) |
| `secret-scan` | 126-158 | detect-secrets on the tree, gitleaks 8.30.1 (sha256-verified download) on full history |
| `dependency-audit` | 160-179 | Python and npm audit |
| `web` | 181-202 | `npm ci`, API client up to date, lint, format, typecheck, tests, build |
| `image` | 204-228 | Compose build and up with a random masked DB password, `/health` smoke |
| `quickstart-smoke` | 230-248 | Quickstart with a fake Ollama stub; the file says it is a plumbing check, not a quality signal |

Hardening choices: `permissions: contents: read` (lines 8-9), every action pinned by commit SHA (for example `actions/checkout@3d3c42e...`, line 24), `persist-credentials: false`, and uv 0.13.6 kept in sync with the Dockerfile.

**Broken catalogue fails CI.** `tests/repo/test_catalogue_validation.py` copies the catalogue to a temp folder, applies a broken mutation, and expects exit 1 with a known message (`test_broken_catalogue_fails`, line 211; `test_unmodified_copy_passes`, line 136). The real catalogue is never touched.

**Evidence.** PR #1, run 41307162676: both `check` jobs 75 passed, `image` healthy (PROGRESS history, P1.4-04).

### P1.5 Contracts and plugin contract v0

**What was built.** Four things: the `SourceAnchor` v1 contract, ADR-0008 with a static independence test, small bilingual fixtures, and the technique catalogue loader plus the plugin protocol and registry v0.

#### Source anchors (`packages/contracts`)

`packages/contracts/src/rag_foundry_contracts/source.py` (version 1.1 today; v1 in P1.5). Everything is frozen with `extra="forbid"` (lines 36-37).

- `SourceRef` (lines 40-46): provider namespace, document id, document version id, extraction view id. It points to *immutable* things.
- `TextRange` (lines 49-62): zero-based, half-open range of **Unicode code points**, not UTF-8 bytes and not UTF-16 units. This matters for Arabic and emoji: a code point count is the same in Python, in Postgres `char_length`, and in the stored text.
- `PageRegion` (lines 65-78): a normalized `[0,1]` rectangle, top-left origin.
- `Precision` (lines 81-86): `exact_text`, `exact_region`, `approximate_region`, `page_only`, `unavailable`.
- `SourceAnchor` (lines 89-138). Note there is no chunk id and no index id: anchors survive rechunking.

The key rule is "an anchor must not claim more precision than the data it carries":

```python
    @model_validator(mode="after")
    def _precision_backed_by_data(self) -> Self:
        # An anchor must not claim more precision than the data it carries.
        if self.precision is Precision.EXACT_TEXT and self.text_range is None:
            raise ValueError("precision exact_text requires text_range")
        if self.precision in (Precision.EXACT_REGION, Precision.APPROXIMATE_REGION) and not self.regions:
            raise ValueError(f"precision {self.precision.value} requires regions")
        if self.precision is Precision.PAGE_ONLY and self.page_index is None:
            raise ValueError("precision page_only requires page_index")
```
(lines 125-133)

Also `exact` must have the same length as its `text_range` (lines 116-123). Version handling: `check_contract_version` accepts any `1.x` and raises `UnsupportedContractVersionError` for other majors or bad strings (lines 26-33).

The JSON Schema is committed in `packages/contracts/schemas/source-anchor.v1.json`, and a drift test checks it matches the models (`test_committed_schema_matches_models`, `tests/contracts/test_source_anchor.py:145`). Another test checks the schema has no retrieval or consumer keys (line 164). Line endings are pinned to LF via `.gitattributes` so the schema bytes are equal on Windows and Linux.

**Fixtures.** `packages/contracts/fixtures/sources/` holds `en_short.txt`, `ar_short.txt`, `mixed_short.txt` (mixed script with emoji), `anchors.json` (11 anchors) and `PROVENANCE.md`. The Arabic text is still marked "pending native-speaker review" (PROGRESS line 59).

#### Independence (ADR-0008)

`tests/repo/test_independence.py` is stdlib-only. It scans all manifests, the lockfile and Python sources for the forbidden consumer name and for `path = "..."` sources that escape the repo root (lines 1-30). So RAG Foundry cannot quietly start to depend on a sibling checkout.

#### Catalogue loader (`packages/techniques`)

`packages/techniques/src/rag_foundry_techniques/catalogue.py`.

- `TechniqueEntry` (lines 18-38) is frozen, `extra="forbid"` and `strict=True`: a string `"4"` is not accepted for `phase`.
- `load_catalogue(path)` (lines 72-117) opens the file read-only and then checks, in order: root is an object; `schema_version` is exactly the int `2` (line 81 also rejects `True` or `2.0` by testing `type(version) is not int`); `techniques` is a list; the three allowed lists exist; `allowed_plugin_kinds` maps exactly the allowed categories to known plugin kinds (`_parse_kind_map`, lines 120-139). Then for every entry: Pydantic validation, allowed status/catalog_status/category, **no `proposed` entries** (lines 109-111, because proposals live in the app database until a human approves), entry rules, and no duplicate ids.
- `_check_entry_rules` (lines 142-159): id looks like `C01`; `roadmap_step` looks like `P3.4`; `phase` equals the step's phase; `date_added` is a real date; `primary_source` is null or https; `validated` needs an `evidence_path`.

Every error is a `CatalogueError` with the entry id. None of the technique errors subclass `KeyError` or `LookupError` (`errors.py`, docstring line 1). That avoids a classic bug: a generic `except KeyError` silently swallowing "unknown technique".

The catalogue file's own structure: top-level `schema_version`, `status`, `schema_notes`, `allowed_statuses`, `allowed_catalog_statuses`, `allowed_categories`, `allowed_plugin_kinds`, `completion_policy`, `techniques` (72 entries) and `curriculum_revision`. Each entry has `id`, `name`, `category`, `family`, `phase`, `roadmap_step`, `legacy_milestone`, `status`, `catalog_status`, `mechanism`, `acceptance`, `requirements_note`, `primary_source`, `date_added`, `implementation_path`, `evidence_path`, `production_eligible` and optional `design_reference`.

#### Plugin protocol and registry v0

`packages/techniques/src/rag_foundry_techniques/protocol.py`:

- `PluginKind` (lines 13-25): 12 kinds, from `chunker` to `evaluator`. A test pins the count (`test_plugin_kind_has_twelve_members`, `tests/techniques/test_registry.py:120`).
- `Fidelity` (lines 28-31): `faithful`, `adaptation`, `simulation`. This makes honesty part of the type: a plugin must say whether it follows the paper or adapts it.
- `PluginManifest` (lines 34-42): `technique_id`, `kind`, semantic `version`, `fidelity`, `required_capabilities`, and a `config_model` class.
- `TechniquePlugin` (lines 45-54): a `Protocol` that only requires a class-level `manifest`. Kind-specific methods came later (P3.4, frozen as v1 in P7.1).

`packages/techniques/src/rag_foundry_techniques/registry.py`, class `TechniqueRegistry` (line 21):

- `check(plugin_cls)` (lines 26-44) validates without changing state: a real `PluginManifest`; the id is in the catalogue (else `UnknownTechniqueError`); the kind is allowed for the entry's category (else `PluginKindError`); the config model sets `extra="forbid"`; no duplicate (`DuplicatePluginError`).
- `register` (lines 46-49) calls `check` then stores the class.
- `plugin(tid)` (lines 54-61): unknown id raises `UnknownTechniqueError` (from `catalogue.get`); a known id with no plugin raises `TechniqueUnavailableError` with the catalogue status. This is the "explicit unavailable" rule: never fall back silently to another technique.
- `validate_config(tid, raw)` (lines 63-64) validates raw config with the plugin's strict model.

**Done when.** "Registry loads all 72 entries; an unknown technique ID fails with an explicit error." Tests: `test_real_catalogue_loads_and_is_not_modified` (`tests/techniques/test_catalogue.py:20`), `test_fresh_registry_every_entry_known_but_unavailable` and `test_unknown_id_raises_everywhere` (`tests/techniques/test_registry.py:52`, `:65`). `tasks.py check` 137 passed (PROGRESS line 59). The first Linux CI run failed on a placeholder link of three dots that Windows resolves and Linux does not; fixed in commit c2105f1, then run 41310101580 passed on both systems (PROGRESS history, 2026-11-01).

**Limits.** Arabic fixtures await native-speaker review. Third-party plugin discovery (`discovery.py`) arrived later in P7.1.

---

## Phase 2: Provider layer

### Goal

Every later step calls models. So before any RAG feature, Phase 2 builds one provider-agnostic layer: our own ports, honest capability flags, a registry, a fake provider for offline tests, a local default (Ollama), one paid provider (Anthropic), any OpenAI-compatible server, per-stage model selection, retries, deadlines, hard budgets, and a usage and cost ledger. The non-negotiable rule from `CLAUDE.md`: "Model calls only through `packages/providers` ports; no vendor SDK imports elsewhere. Local Ollama path must work with zero paid keys."

Status: P2.1 to P2.4 `done`; P2.5 `in_progress` because the live Anthropic run of the contract suite is waiting for the owner (rotate the old key, then run it). The live Ollama run of P2.5 passed: 14 passed in 39.27 s on 2026-11-05 (PROGRESS history).

### The flow

1. P2.1: ports, capability flags, profiles, registry, typed errors, fake provider, reusable contract checks.
2. P2.2: direct Ollama adapter on httpx (LiteLLM dropped).
3. P2.3: direct Anthropic adapter, env-only keys, usage and cost ledger, leak tests.
4. P2.4: strict providers config file, OpenAI-compatible adapter, per-stage model selection with capability validation.
5. P2.5: retry with backoff and per-attempt deadline, per-run hard budgets, one contract suite for all providers.

How a call travels after Phase 2:

```mermaid
flowchart LR
  C[Caller: answering, chunking, indexing...] -->|ChatModel port| R[ResilientChatModel<br/>retries + 300 s deadline]
  R --> B[BudgetedChatModel<br/>reserve worst case, settle]
  B --> L[RecordingChatModel<br/>append Usage to ledger]
  L --> AD[Adapter: Ollama / Anthropic / OpenAI-compatible / fake]
  AD -->|one HTTP attempt, httpx| P[(Model server)]
  CFG[providers.json] --> RP[resolve_pipeline<br/>stage needs vs profiles]
  RP --> BR[build_registry<br/>bind only used stages]
  BR --> R
```

### Ports vs adapters (the core idea)

A **port** says *what* the app needs, in our own types. An **adapter** says *how* one vendor does it. The rule in `ports.py` (docstring, lines 1-6): adapters make **one** HTTP attempt; retries, deadlines and budgets are wrappers. And: every failure after a request is sent must be a `ProviderCallError`; any other `ProviderError` means "raised before I/O". The budget uses that difference to decide whether money may have been spent.

Ports in `packages/providers/src/rag_foundry_providers/ports.py`, all async and `runtime_checkable` Protocols:

- `ChatModel` (lines 27-39): `complete(request)` and `stream(request)`. A stream yields exactly one chunk carrying `usage` and `finish_reason`, and it is the last chunk.
- `RawCompletionModel` (lines 42-48): raw prompt completion with token log probabilities (used by the Self-RAG adaptation later).
- `EmbeddingModel` (lines 51-59): `embed(texts, input_type="document"|"query")`. Empty input returns empty vectors and zero tokens.
- `Reranker` (lines 62-72): items are unique input indices, sorted by score descending, ties by index ascending, capped by `top_n`. A reranker returns indices, so it cannot invent new candidates.
- Later additions: `SparseEncoder` (P5.1), `TokenEncoder` (P7.5), `PageImageEncoder` (P7.5).

Why our own ports instead of a framework's types? `tests/repo/test_no_vendor_sdk.py:120` (`test_providers_do_not_import_langchain`) keeps LangChain types out of the providers package. Business code depends only on `ChatRequest`, `ChatResult`, `Usage` and friends from `messages.py` and `usage.py`.

`check_chat_request` (lines 123-141) is shared by adapters. It looks at the request and lists every capability it needs: tools or tool messages need `tool_calling`; `response_schema` needs `structured_output`; streaming needs `streaming`; `cache_breakpoint="system"` needs `prompt_cache_control`. If the profile does not declare one as `True`, it raises `MissingCapabilityError` before any I/O.

### P2.1 Provider ports and registry

**Capability flags and profiles.** `packages/providers/src/rag_foundry_providers/capabilities.py`.

- `Capability` (lines 19-31) has 12 values: `chat`, `streaming`, `tool_calling`, `structured_output`, `vision`, `embeddings`, `token_embeddings`, `multivector`, `reranking`, `local`, `prompt_cache_control`, `raw_logprobs`.
- `Capabilities` (lines 39-55) is the honest part: flags are **tri-state** `bool | None`. The docstring says it: "None means not declared and never counts as supported." So a missing flag is never treated as "yes". Plus `local` (bool), `context_window`, `max_output_tokens`, `embedding_dim`.
- `ModelProfile` (lines 58-85): `id`, `provider` (an endpoint id), `model`, `kind` (`chat`, `embedding`, `reranker`, `sparse`), capabilities, and four optional USD-per-million-token rates as `Decimal`. `extra="forbid"` means a field for an API key is rejected, so a profile never holds a credential. `_check_kind` enforces: embedding profiles need `embedding_dim`; only embedding profiles may have it; chat-only flags cannot be `True` on other kinds.
- `declared(cap)` (lines 87-98) derives `chat`, `embeddings` and `reranking` from `kind`, `local` from the flag, and reads the rest.

**Registry.** `packages/providers/src/rag_foundry_providers/registry.py`. The docstring (lines 1-4) states the design: "No config loading, no default profiles, no global state, and no fallback to another profile."

- `add_profile` refuses duplicates (`DuplicateProfileError`).
- `bind(pid, model)` (lines 59-67) checks that the adapter's own `profile` equals the registered one (so an adapter cannot claim different capabilities), and that it implements the right port (`ProfileKindError`).
- `chat`, `embedding`, `reranker` getters check the kind and raise `ProviderUnavailableError` when a known profile has no bound adapter.
- `validate_requirements(reqs)` (lines 93-108) checks *all* stages before a job starts and raises **one** `MissingCapabilityError` listing every gap, sorted by stage and capability. The user sees all problems at once, not one per run.

**Typed errors.** `packages/providers/src/rag_foundry_providers/errors.py`. None subclass `KeyError` or `LookupError` (line 1). Main ones: `UnsupportedRequestError`, `UnknownProfileError`, `ProfileKindError`, `ProviderUnavailableError`, `MissingCapabilityError` (carries `CapabilityProblem` items, lines 78-100), `MissingCredentialError` (names the variable only, lines 120-125), `ProviderCallError` (lines 160-186). The `ProviderCallError` message holds only profile id, reason and HTTP status. `usage`, `request_id` and `retry_after_s` are attributes, never in the message, `str` or `repr`. The closed set of reasons is `ProviderCallReason` (lines 129-143).

**Usage.** `usage.py`: `Usage` (lines 43-61) records profile, provider, model, operation, uncached input tokens, output tokens, cache read and write tokens, `cache_read_reported`, `token_source`, latency and `estimated_cost_usd`. `TokenSource` (lines 22-26) is `provider` or `estimated`, so a cost report can separate real counts from guesses. `estimate_cost` (lines 67-94) computes `tokens * rate / 1e6` in `Decimal` and returns `None` when a needed rate is unknown: "never invented".

**Fake provider.** `fake.py` is standard library only and deterministic:

- `FakeChatModel` (lines 131-160) answers `"[fake] " + last user message`; token count is whitespace words (`_tokens`, lines 110-111); usage is `ESTIMATED`.
- `FakeEmbeddingModel._vector` (lines 241-253) hashes `model \0 input_type \0 text` with SHA-256 in counter mode until it has `dim * 4` bytes, maps each 32-bit integer to `[-1, 1]`, and L2-normalizes. Same text gives the same vector on every machine, and golden values are stable across `PYTHONHASHSEED` (PROGRESS history, P2.1).
- `FakeReranker` (lines 264-285) scores by Jaccard overlap of lowercase word sets and sorts by `(-score, index)`.
- `StepClock` (line 51) makes latency deterministic.

**Contract checks.** `contract_checks.py` holds reusable async checks such as `check_chat_complete` (line 91), `check_chat_arabic` (line 99), `check_chat_stream` (line 105), `check_embed_input_types` (line 220), `check_rerank_order` (line 244) and `check_registry_validates_own_capabilities` (line 319). Each has a negative test in `tests/providers/test_contract_checks_negative.py` that proves the check can fail.

**Network guard.** `tests/providers/conftest.py` blocks non-loopback socket connects in provider tests (lines 36-48). The file says it is not an isolation or security boundary.

**Evidence.** 154 provider tests; `tasks.py check` 297 passed (PROGRESS line 60).

### P2.2 Local default: Ollama, and why LiteLLM was dropped

**The LiteLLM decision.** ADR-0001 first chose LiteLLM as the default adapter (Decision item 5). On 2026-11-02 the P2.2-01 verification checked LiteLLM against official sources. It fit technically, but the "Update 2026-11-02 (P2.2)" section of `docs/decisions/ADR-0001-provider-agnostic-layer.md` (lines 56-63) lists the reasons for the user's decision to use direct httpx adapters instead:

- A supply-chain incident: advisory GHSA-5mg7-485q-xm76 says litellm 1.82.7 and 1.82.8 shipped credential-harvesting malware. And every release outside the newer GHSA-w4c7-34wj-hqm8 range was under two weeks old, so no version met the project's pin rule.
- The wheel is about 36 MB with heavy dependencies.
- LiteLLM cannot tell whether token counts came from Ollama or from its own tokenizer, so `token_source` could not be set honestly.
- LiteLLM did not forward a per-call timeout on the Ollama embedding path.

The question was re-checked at P2.3 and P2.4; the "Update 2026-11-03 (P2.4)" section (line 179) says LiteLLM is "still not used and not recommended". The ports did not change: that is the point of ports.

**What was built.** `adapters/ollama.py` and `adapters/_ollama_http.py`, behind the optional extra `rag-foundry-providers[ollama]` = `httpx==0.28.1`.

- `post_json` (`_ollama_http.py:56-88`): one POST, `trust_env=False` (ignore proxy env and `.netrc`), `follow_redirects=False`, explicit timeout. Errors map to `ProviderCallError` without echoing content (`map_http_error`, lines 29-44: connect errors → `connection`, other timeouts → `timeout`, protocol/decoding errors → `bad_response`). Status 404 → `model_not_found`.
- `OllamaEmbeddingModel` (`ollama.py:82`) calls `POST /api/embed` with `"truncate": False` (lines 113-114), so Ollama refuses too-long input instead of cutting it silently.
- `OllamaChatModel` (`ollama.py:264`) calls `POST /api/chat` with NDJSON streaming, `think: false` (line 308, so thinking text never becomes the answer) and `options.num_ctx` from the profile's `context_window` (line 299; default 8192), because Ollama would otherwise silently truncate to its own default of 2048 (comment line 167).
- `token_source` is `provider` only when Ollama returns counts; otherwise `estimate_tokens` (`_ollama_http.py:19-26`, `ceil(chars/4)`) is used and marked `estimated`.

Also added: `Settings.ollama_base_url` with strict URL validation.

**Evidence.** The user approved installing Ollama natively (0.40.13) and pulling `gemma4:e4b` (6.6 GB) and `bge-m3` (1.2 GB). `RAG_LIVE_OLLAMA=1 uv run pytest tests/live -m live -q`: 14 passed in 3 runs in a row, embedding dimension 1024. One early flaky check (stream text equals complete text) was moved to deterministic-only checks because real models sample (PROGRESS history, P2.2).

### P2.3 First paid provider: Anthropic, keys and the ledger

**Env-only keys.** `adapters/_keys.py:17-26`, `read_api_key(env_var)`: reads `os.environ` at call time, strips, and accepts only printable ASCII without spaces (`[!-~]+`). Anything else raises `MissingCredentialError(env_var)`, which names the variable, never the value. The key is held as `SecretStr`. The providers config holds only the *name* of the variable (`api_key_env`, `config.py:67`, pattern `^[A-Z][A-Z0-9_]{0,63}$`).

**The Anthropic HTTP layer.** `adapters/_anthropic_http.py`:

- `ANTHROPIC_VERSION = "2026-10-21"` (line 26), verified from official docs on 2026-11-02.
- `build_headers` (lines 55-66) sends `Authorization: Bearer <key>` (the documented primary method; `x-api-key` is not sent). It re-checks the key characters, because httpx would otherwise raise errors that echo the header value.
- `_STATUS_REASON` (lines 32-44) maps 400 → `invalid_request`, 401/403 → `auth`, 402 → `billing`, 404 → `model_not_found`, 429 → `rate_limited`, 500 → `server_error`, 504 → `timeout`, 529 → `overloaded`. `anthropic_status_error` (lines 79-98) never copies `error.message`, keeps a request id only if it matches `^req_...$`, and parses `Retry-After` as delta-seconds only (`parse_retry_after`, `errors.py:151-157`: 1 to 6 ASCII digits, nothing else).
- `post_messages` (lines 101-137). Look at this part:

```python
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        failure = map_http_error(httpx, exc, profile_id)
    # Raised outside the except block so no __context__ (whose request headers hold the key) is attached.
    if failure is not None or response is None:
        raise failure or ProviderCallError(profile_id, "connection")
```
(lines 121-125)

If you `raise` inside an `except` block, Python attaches the original exception as `__context__`. The original httpx exception holds the request, and the request holds the `Authorization` header. A traceback logger would print the key. Raising *outside* the block avoids that. This bug class was found in review: "malformed-key leak via httpx/h11 and leaked `__context__` fixed" (PROGRESS history, P2.3).

**The Anthropic chat adapter.** `adapters/anthropic.py`. The module docstring (lines 1-26) records owner decisions: `temperature` is refused before any HTTP call (the API returns 400; code at lines 228-231); thinking is set per model (Haiku 5.5 `{"type": "disabled"}`, Sonnet 5.5 `{"type": "between_tools"}`); default `max_tokens` 1024 for Haiku and 16384 for Sonnet; usage is provider-sourced; refusals raise `ProviderCallError("refused")` with billed usage on `.usage`. Prices live in `_PRICES` (lines 87-110): Haiku 0.10 in / 0.50 out / 0.01 cache read / 0.125 cache write per million tokens, Sonnet 2 / 10 / 0.10 / 2.50, with a source URL and retrieval date. Haiku cost becomes `None` above 100,000 prompt tokens, because the dearer tier is not in the profile; the code never uses the cheaper rate there. Note: the docstring (lines 24-25) still says structured output is not implemented; the code later gained a `response_schema` path (lines 223-227) and the config allows `structured_output` for the `anthropic` adapter (`config.py:37-42`). Tool calling and vision are still refused for Anthropic.

**Usage and cost ledger.** `ledger.py`:

- `UsageLedger` (lines 37-72): append-only and thread-safe, "No remove or clear by design". `totals()` returns calls, token sums, and `cost_usd`, which is `None` if any record has an unknown cost (you never get a partial sum that looks complete), plus `unknown_cost_calls` and `estimated_token_calls`.
- `RecordingChatModel` (lines 75-112) appends each successful call's usage. If a call fails but carries billed usage (a refusal), it records that once. A stream records when its final usage chunk arrives; a guard flag prevents double records.
- `RecordingEmbeddingModel` (lines 115-131) does the same for embeddings.

The ledger is in memory for one run; it is not persisted by Phase 2.

**Key status for UIs.** `key_status.py:11-20` returns only `present`, `missing` or `not_required`. It reads the key and deletes the local reference. The settings view (P9.3) uses this to show key presence, never values.

**Leak tests.** Tests use a sentinel key and DEBUG logging, then search logs, error messages, `repr` and ledger records for the sentinel: `test_leak_check_logs_errors_objects` (`tests/providers/test_anthropic_http.py:141`), `test_status_mapping_no_message_leak` (line 115), `test_leak_check_adapter_ledger_and_repr` (`tests/providers/test_anthropic_chat.py:689`), `test_present_and_not_leaked` (`tests/providers/test_key_status.py:8`). The tests use httpx `MockTransport`, so the real httpcore/h11 logging path is not exercised in tests; the reviewer probed a real loopback client by hand and found no leak (PROGRESS history, P2.3).

**Evidence.** Live run with the owner's key set only for one command: 9 passed in 7.12 s, 5 calls on `claude-haiku-5-5`, 74 input and 84 output tokens, `token_source=provider`, total USD 0.0000494 against a 0.05 cap (PROGRESS history, 2026-11-02). A key had also been pasted into chat earlier; it was not used or stored, and the owner was asked to revoke it.

### P2.4 Any provider, per pipeline

**Strict providers config.** `packages/providers/src/rag_foundry_providers/config.py`. The format is JSON, schema version 1 (YAML was dropped, ADR-0001 P2.4 update). Example: `config/providers.example.json`.

- `AdapterName` is the closed set `fake`, `ollama`, `anthropic`, `openai_compatible`; `StageName` is the closed set of seven stage roles: `generator`, `embedder`, `reranker`, `query_transform`, `judge`, `chunk_llm`, `scout` (lines 31-33).
- `Endpoint` (lines 59-104) is where a provider is reached: `adapter`, `base_url`, `api_key_env` (a name), `local`, and three OpenAI-compatible settings. `_check_adapter_rules` (lines 80-104): fake takes no URL or key; the OpenAI-compatible settings are only for that adapter; a non-local OpenAI-compatible endpoint must set `default_max_tokens` (so its cost can be bounded); Ollama and OpenAI-compatible need `base_url`; Anthropic needs `api_key_env`; and any key requires an `https` URL unless the host is loopback.
- `ProvidersConfig._cross_checks` (lines 143-171): no duplicate ids; each profile names a real endpoint; a profile's `local` equals its endpoint's `local`; a profile may not declare `tool_calling`, `structured_output` or `vision` as `True` if its adapter does not implement it (`_IMPLEMENTED`, lines 37-42); each stage names a real profile.
- Rates must be JSON *strings* such as `"0.10"`, not numbers (`_rate_problems`, lines 107-123), because JSON floats can lose precision.
- Error safety: `_wrap` (lines 178-195) turns Pydantic errors into `(location, problem)` pairs with no input values; unknown keys show as `<unknown key>` because a key name could itself be a pasted secret. `parse_providers_config` raises outside the `except` block so no `__cause__` carries values (lines 198-208). `load_providers_config` (lines 220-243) reads at most 1 MiB, UTF-8 only, and rejects duplicate JSON keys.

**OpenAI-compatible adapter.** `adapters/openai_compat.py` with `_openai_http.py`: chat via `POST {api_base}/chat/completions` (complete and SSE stream) and embeddings via `POST {api_base}/embeddings`. One adapter covers LM Studio, vLLM, Moonshot (Kimi) and OpenAI. Endpoint settings decide whether to send `max_tokens` or `max_completion_tokens`, whether `temperature` is allowed (default: allowed only for local endpoints), and the default output cap (owner decision: 4096 for paid endpoints, example Moonshot). Tool calling, structured output and vision are refused for this adapter today (`_IMPLEMENTED["openai_compatible"]` is empty).

**Adapter factories.** `factories.py`: an `AdapterRegistry` (lines 114-152) of named factories with `kinds`, `requires_base_url` and `requires_api_key`. `build` refuses an unknown adapter (`UnknownAdapterError`) or a kind the adapter cannot build (`UnsupportedModelKindError`, for example an Anthropic embedding model, since Anthropic has no embeddings API). Adapters are imported lazily inside `build`, so a missing optional dependency only matters when that adapter is used. `default_adapter_registry` (lines 155-159) registers fake, Ollama, Anthropic and OpenAI-compatible. (Factories were reshaped in P3.6, ADR-0014.)

**Per-stage model selection.** `pipeline.py`. The docstring (lines 1-5): "`resolve_pipeline` reads no environment variable and constructs no adapter; `build_registry` reads a key only for a bound profile."

```python
def resolve_pipeline(config: ProvidersConfig, needs: Mapping[str, StageNeed]) -> dict[str, StageRequirement]:
    bound: Mapping[str, str] = config.stages
    unbound = tuple(stage for stage in needs if stage not in bound)
    if unbound:
        raise UnboundStageError(unbound)
    reqs = {
        stage: StageRequirement(
            profile_id=bound[stage],
            required=need.required | {_KIND_CAPABILITY[need.kind]},
        )
        for stage, need in needs.items()
    }
    _profiles_registry(config).validate_requirements(reqs)
    return reqs
```
(lines 49-67, docstring removed)

A `StageNeed` (lines 29-39) is a model kind plus extra capabilities, for example `StageNeed(kind="chat", required={"tool_calling"})`. `resolve_pipeline` turns each need into a requirement that includes the kind capability (`chat`, `embeddings` or `reranking`), then validates all stages at once. A pipeline that needs `tool_calling` on a profile without it fails here, **before** any adapter is built or key is read.

`build_registry` (lines 70-114) then binds adapters only for profiles that the requested stages use. An unbound paid profile needs no key (`test_unbound_paid_profile_needs_no_key`). A missing key for a bound profile raises `MissingCredentialError` naming only the variable (`test_missing_key_for_bound_profile_names_variable_only`).

**Done when** (roadmap): "Pipeline needing `tool_calling` is rejected for a model without it; two stages use different providers in one test." Tests: `test_done1_tool_calling_rejected_before_any_adapter` and `test_done2_two_stages_on_two_providers` (`tests/providers/test_pipeline_selection.py:121`, `:135`, the second binds a fake chat stage and an Ollama embedding stage). Offline 807 passed, 23 skipped (PROGRESS line 63). Live OpenAI-compatible tests (LM Studio, vLLM, Moonshot) were not run.

### P2.5 Resilience and budgets

The owner made ten decisions, D1 to D10, recorded in ADR-0001 "Update 2026-11-04 (P2.5)" (lines 182-200).

**Ownership.** Retries and deadlines live only in wrappers in `packages/providers`. Adapters do one attempt. Domain and technique code never retries model calls. The wrapper order is fixed:

`Resilient( Budgeted( Recording( adapter ) ) )`

Why this order? Each retry attempt passes through `Budgeted`, so **every attempt** is budget-checked and reserved. Each attempt passes through `Recording`, so every billed attempt is recorded. And a budget error is raised inside the retry loop but is never retryable, so the run stops. You can see the order built in `pipeline.py:_wrap` (lines 117-136) and in the answering runner's `ollama_model_factory` (`runner.py:47-67`).

#### Retry with backoff and a deadline

`packages/providers/src/rag_foundry_providers/resilience.py`.

Defaults (lines 21-25): 3 attempts (D1), backoff uniform random 20 to 30 s, or 1 to 2 s for local models (D2, amended 2026-12-23), `Retry-After` above 60 s fails at once (D2), 300 s per attempt (D4). These are long waits on purpose: they match real provider rate-limit windows. Sleep and random source are injected so tests never wait.

The decision logic:

```python
    def _delay(self, error: ProviderCallError, attempt: int) -> float | None:
        if attempt >= self._policy.max_attempts:
            return None
        retryable = error.reason in RETRYABLE_REASONS or (
            error.reason == "timeout"
            and self._policy.retry_timeouts_for_local
            and self._profile.capabilities.local is True
        )
        if not retryable:
            return None
        jitter = self._rng.uniform(self._policy.backoff_min_s, self._policy.backoff_max_s)
        if error.retry_after_s is None:
            return jitter
        if error.retry_after_s > self._policy.max_retry_after_s:
            return None
        return max(error.retry_after_s, jitter)
```
(lines 56-72, docstring removed)

- Retried reasons (D3): only `connection`, `rate_limited`, `overloaded`, `server_error` (`RETRYABLE_REASONS`, `errors.py:146-148`). A `timeout` is retried only for local profiles: a paid call that timed out may still be running and billing.
- Never retried: `auth`, `billing`, `invalid_request`, `input_too_long`, `model_not_found`, `refused`, `bad_response`, budget errors. They are raised at once.
- After the last attempt, the last real typed error is raised.

The deadline: `ResilientChatModel.complete` (lines 109-121) wraps each attempt in `asyncio.timeout(attempt_timeout_s)` and turns `TimeoutError` into `ProviderCallError(profile, "timeout")`. The wait happens outside the `except` block so the timeout carries no cause or context. For streams (lines 123-155), the deadline covers the whole stream; a stream is retried **only if it failed before its first chunk**. After a chunk was yielded, the error is raised, because the caller has already seen part of an answer and a retry would duplicate text. The inner stream is always closed in `finally`.

#### Budget caps and typed errors

`packages/providers/src/rag_foundry_providers/budget.py`. The idea is **worst-case reservation**: before every attempt, reserve the most this call could cost; refuse if spent + reserved + worst case would pass the cap; after the call, replace the reservation with the real cost.

`RunBudget` (lines 51-115):

- Constructor: `max_usd` must be a finite `Decimal >= 0`; floats are refused (line 53-54). `max_calls` is an optional int.
- `reserve(profile, worst)` (lines 65-77): local profiles reserve 0 USD but still count a call (D6). It raises `BudgetExceededError(profile, "calls", ...)` or `BudgetExceededError(profile, "usd", cap, spent, reserved, requested)`.
- `release` (lines 79-86): gives back the reservation and the call slot (for errors raised before any I/O).
- `settle(reservation, usage, unbilled=False)` (lines 88-106): real cost if known; unknown cost keeps the full reservation as spent and counts an `unsettled` call; `unbilled=True` settles to 0 USD. Each reservation settles at most once.
- All of it under a `threading.Lock`.

Worst case per attempt, D9 (`worst_case_chat_cost`, lines 134-153): input bound = UTF-8 **bytes** of all message contents, tool call JSON, tool specs and response schema, plus 64 framing tokens; output bound = `request.max_output_tokens` or the adapter's default cap; input priced at the higher of input rate and cache-write rate. Bytes are an upper bound on tokens for normal tokenizers, so the reservation is safe even for Arabic text. A paid profile with no rate or no output cap cannot be bounded and raises `UnboundedCostError` before the call (D7). Embeddings reserve input only (lines 156-162).

How a call ends decides what is spent (`_finish`, lines 165-193):

| How the call ended | Budget effect | Decision |
|---|---|---|
| Usage known (result, final chunk, or `error.usage`) | Real cost | D7 |
| Stream already yielded a chunk, no usage | Keep full worst case | D8 |
| `ProviderCallError` with non-2xx status and no usage (for example 503) | 0 USD, call still counted | D7 |
| `ProviderCallError` with 2xx but unparsable body | Keep worst case (may be billed) | D7 |
| Other `ProviderError` (validation before I/O) | Release reservation and call slot | D7 |
| Connection error, timeout, cancel, unknown exception | Keep full worst case | D7, D8 |

`BudgetedChatModel` (lines 196-243) and `BudgetedEmbeddingModel` (lines 246-272) call `_finish` in a `finally` block, so settlement happens exactly once however the call ends, including `CancelledError` (they catch `BaseException`).

Budget errors (`errors.py:189-235`) are all `BudgetError`, **never** `ProviderCallError`, so the retry wrapper can never retry them:

- `BudgetExceededError`: numbers and profile id only.
- `UnboundedCostError`: a paid profile lacks a rate or output cap.
- `BudgetRequiredError`: a run binds non-local profiles without a budget (D5: no default amount; `build_registry` raises it before building any adapter or reading any key, `pipeline.py:104-106`).

Rerankers are bound unwrapped, so a paid reranker would bypass the budget. Therefore `build_registry` refuses any non-local reranker with `ProviderUnavailableError` (lines 100-103). The comment says "until P5.5".

**Retry metadata.** P2.5 added `retry_after_s` on `ProviderCallError` and 429 classification: OpenAI `insufficient_quota` and Moonshot `exceeded_current_quota_error` map to `billing` (not retried); Moonshot `engine_overloaded_error` maps to `overloaded` (ADR-0001, P2.5 update).

**One contract suite for every provider.** `tests/providers/test_contract_suite.py` runs the same chat and embedding checks against fake, Ollama, Anthropic and OpenAI-compatible adapters through the full wrapped registry, with mocked transports and sentinel keys (`test_chat_contract_through_registry`, line 283; `test_embedding_contract_through_registry`, line 290). Key tests for the roadmap's "done when":

- `test_budget_overrun_stops_the_run_before_any_request` (line 330): a budget overrun raises `BudgetExceededError` before any HTTP request.
- `test_503_then_200_is_one_success_with_one_ledger_record` (line 347).
- `test_budget_runs_out_on_attempt_two_raises_budget_error_not_the_503` (line 386).
- `test_non_local_profile_without_budget_is_refused_before_anything_is_built` (line 366).
- `test_non_local_reranker_is_unavailable_until_p5_5` (line 405).

**Evidence.** Offline: 955 passed, 23 skipped (PROGRESS line 64). Live Ollama through the wrapped stack: 14 passed in 39.27 s, `token_source=provider` (2026-11-05). **Not done:** the live Anthropic run of the contract suite (no key in the environment; owner task). That is why P2.5 and Phase 2 stay `in_progress`.

### How Phase 2 is used later

`POST /runs` (Part 0, section 0.3) uses Phase 2 directly: `ollama_model_factory` builds `Resilient(Budgeted(Recording(adapter)))` (`runner.py:47-67`), with a `RunBudget` of 0 USD and `max_calls = 2 * max_attempts` (lines 174-177), and refuses any non-local model (lines 179-180). Local calls never touch the USD cap but still count toward `max_calls`, so a run cannot loop forever.

### Phase 2 limits and open items

- Live Anthropic run of the P2.5 contract suite: not run (owner task after key rotation).
- Live OpenAI-compatible runs (LM Studio, vLLM, Moonshot): not run.
- Whether Moonshot K3 reasoning tokens fall inside `max_completion_tokens` is not confirmed (ADR-0001 D9 caveat).
- The usage ledger is in memory per run; Phase 2 does not persist it. (PROGRESS lists "O6 provider usage ledger wiring" for Scout as an open item.)
- The network guard in provider tests is a test helper, not a security boundary, and does not cover the Windows proactor connect path (PROGRESS history, P2.1).
- `anthropic.py` docstring lines 24-25 are stale about structured output (see P2.3).

---

## Key terms

- **Abstain**: the system answers "not enough evidence" with a typed reason (for example `low_score`, `citation_unresolved`) instead of guessing.
- **Adapter**: concrete code that talks to one vendor or server and implements a port. In this repo: fake, Ollama, Anthropic, OpenAI-compatible, llama.cpp (raw completion).
- **Anchor (source anchor)**: a stable pointer to an exact span (Unicode code points) or region in an immutable extraction view. It has no chunk id, so it survives rechunking.
- **Budget (RunBudget)**: per-run hard cap in USD and calls. It reserves the worst case before each attempt and settles to the real cost after.
- **Capability flag**: a declared feature of a model profile (`streaming`, `tool_calling`, ...). Tri-state: `True`, `False` or `None` (not declared, never counts as supported).
- **Catalogue**: `config/techniques.json`, 72 technique entries with status and roadmap step. Proposed entries never live in the repo file.
- **Composition root**: the one place that picks concrete classes and wires them: `apps/api/.../container.py` and `apps/worker/.../main.py`.
- **Contract (public)**: a versioned JSON shape (Pydantic model plus committed JSON Schema) that other systems may rely on, for example `SourceAnchor` v1.x.
- **Deadline**: the 300 s limit per attempt in the retry wrapper; separate from the run deadline in runtime settings.
- **Endpoint**: in the providers config, where a provider is reached (adapter, base URL, key variable name, local flag).
- **Fidelity**: a plugin's honesty label: `faithful`, `adaptation` or `simulation`.
- **Immutable version**: a row that never changes after insert (document version, extraction view, index version, chunk, prompt template). Changes create a new version.
- **Ledger (UsageLedger)**: append-only in-memory list of `Usage` records for a run; totals are `None` when any cost is unknown.
- **Local profile**: a model that runs on your machine (`local: true`); never blocked by the USD cap, still counted in `max_calls`.
- **Model profile**: id, endpoint, model name, kind, capabilities and optional prices. Holds no secret.
- **Plugin (technique plugin)**: a class with a `PluginManifest`, registered by catalogue id in the `TechniqueRegistry`.
- **Port**: an interface the core code calls (`ChatModel`, `EmbeddingModel`, `Reranker`, ...). Business code depends only on ports.
- **ProviderCallError**: the typed error for any failure after a request is sent; holds a closed `reason`, optional HTTP status, and never request or response text.
- **Retry-After**: a server header saying how long to wait. Parsed as delta-seconds only; above 60 s the call fails at once.
- **Scope**: `(tenant_id, project_id)` taken from authentication, checked on every read and write, and built into composite foreign keys.
- **Stage**: a pipeline role that needs a model: `generator`, `embedder`, `reranker`, `query_transform`, `judge`, `chunk_llm`, `scout`.
- **StageNeed / StageRequirement**: what a stage needs (kind plus capabilities) and which profile serves it; validated all at once before a job starts.
- **Token source**: `provider` (counted by the provider) or `estimated` (counted locally). Keeps cost reports honest.
- **Unit of Work**: one database session and transaction per business operation (ADR-0015).
- **Worst-case cost**: the upper bound of one attempt: UTF-8 bytes of input plus 64, times the input rate, plus the output cap times the output rate.
