# Model providers

All model calls go through provider adapters. The default setup is local: Ollama runs the models on your machine and needs no API keys. Paid providers are optional and are configured the same way.

## The local default: Ollama

The two local models below are the defaults, from [FREE_MODELS.md](../plan/FREE_MODELS.md). Each model keeps its own license, which you must check before redistributing it.

| Role | Model | Notes |
|---|---|---|
| Chat | `gemma4:e4b` | Tool calling, 128K context, about 6.6 GB download (Apache 2.0) |
| Embeddings | `bge-m3` | 1024 dimensions, multilingual, about 1.2 GB (MIT) |

Pull the models with `python scripts/quickstart.py --pull-models`, or with `ollama pull` on the host. The quickstart asks before it downloads, unless you pass `--yes`.

### Where Ollama runs and the URL to use

Set the base URL with `RAG_FOUNDRY_OLLAMA_BASE_URL`. The URL must not contain user info, a query or a fragment.

| Setup | URL |
|---|---|
| API run on the host, Ollama on the host (default) | `http://127.0.0.1:11434` |
| API in Docker Compose, Ollama on the host | `http://host.docker.internal:11434` (set it in `.env`) |
| API in Docker Compose, Ollama in Compose (`--profile ollama`) | `http://ollama:11434` (the Compose default when the variable is unset) |

`.env.example` has these values as comments. Leave them commented out for the zero-key Compose quickstart.

### Quickstart

`python scripts/quickstart.py` takes a fresh clone to a cited answer with Ollama and no keys. It needs Docker Compose. It creates `.env` from `.env.example` with a random database password, which is never printed. It bootstraps the first admin token, which is printed once. It then uploads English and Arabic samples and asks one question in each language. The quickstart uses only the local dev project.

## Other providers: `config/providers.example.json`

Copy `config/providers.example.json` to your own file and point `RAG_FOUNDRY_PROVIDERS_CONFIG_PATH` at it. The example is loadable as it is. It has three parts.

- **`endpoints`**: where a provider is reached. Each has an `id`, an `adapter`, and optionally a `base_url`, an `api_key_env` (the name of a variable, never a value), `local`, and adapter options such as `max_tokens_field`, `supports_temperature` and `default_max_tokens`.
- **`profiles`**: a model on an endpoint. Each has an `id`, a `provider` (an endpoint ID), a `model`, a `kind` (`chat` or `embedding`), declared `capabilities`, and optional cost fields.
- **`stages`**: which profile each pipeline stage uses (`generator`, `query_transform`, `judge`, `embedder`).

Adapters: `fake` (tests only), `ollama`, `anthropic`, and `openai_compatible`.

The example defines these endpoints:

| Endpoint | Adapter | Key variable | Local | Notes |
|---|---|---|---|---|
| `fake` | fake | none | yes | Tests only |
| `ollama` | ollama | none | yes | `http://127.0.0.1:11434` |
| `anthropic` | anthropic | `ANTHROPIC_API_KEY` | no | Profile `anthropic-haiku` uses model `claude-haiku-5-5`. Flat rates apply up to 100,000 prompt tokens. Above that the adapter reports cost as None. |
| `lmstudio` | openai_compatible | none | yes | `http://localhost:1234/v1`. Endpoint only: add a profile for the model you run. |
| `vllm` | openai_compatible | none | yes | `http://127.0.0.1:8001/v1`. Port 8001 is used on purpose, because 8000 is the API port. Endpoint only. |
| `moonshot` | openai_compatible | `MOONSHOT_API_KEY` | no | `https://api.moonshot.ai/v1`. Profile `kimi-k3-1-pro` uses model `kimi-k3.1-pro`. Uses `max_completion_tokens`, does not send temperature, default 4096 output tokens. |

No stage uses a paid or non-local profile by default.

### Per-stage model selection

Each stage in `stages` names a profile. The default bindings are `local-chat` for `generator`, `query_transform` and `judge`, and `local-embed` for `embedder`. To use another model, point a stage at a profile of the same `kind`. Change one stage at a time, so that a result can be traced to one change.

### Capability flags

Each profile declares capabilities, such as `streaming`, `tool_calling`, `structured_output`, `context_window`, `max_output_tokens`, `embedding_dim`, `token_embeddings`, `multivector` and `local`. These are declarations from the configuration file. The Settings page shows them as declared, not measured. Declare only what the model and endpoint support.

### Cost fields and budgets

Cost fields (`cost_per_mtok_in`, `cost_per_mtok_out`, and the cache read and write rates) are USD per million tokens, given as strings. Each call records its estimated cost from these rates. The listed files do not define a budget setting, so this guide does not describe a budget cap.

### Checking the configuration

The **Settings** page in the UI shows the endpoints, profiles and stage bindings the API loaded. It shows the file status (unset, loaded or invalid), and for each endpoint whether its key is present, missing or not needed. The key status is what the API process sees. The worker may have a different environment.

## Keys come only from environment variables

- The config file names a variable with `api_key_env`. It never holds a key.
- Set the variable in the server environment. The variable names in the example are `ANTHROPIC_API_KEY` and `MOONSHOT_API_KEY`. Set them for the API and the worker processes.
- Never put a key in a config file, a committed `.env`, a log, a trace, or the browser. The Settings page shows only whether a key is present.
- With no key, a paid provider fails with an explicit error. The local path does not depend on any key and keeps working. The Settings page shows the key as missing.

## Optional OIDC configuration

OIDC is off by default. Tokens are the default sign-in method.

- Install the `rag-foundry-api[oidc]` extra, which adds PyJWT.
- Set `RAG_FOUNDRY_OIDC_ISSUER`, `RAG_FOUNDRY_OIDC_AUDIENCE`, `RAG_FOUNDRY_OIDC_JWKS_URL` and `RAG_FOUNDRY_OIDC_MAPPING_FILE` together. The server refuses a partial set. None of these is a secret.
- Algorithms default to RS256 and ES256 (`RAG_FOUNDRY_OIDC_ALGORITHMS`). `none` and HS* are always rejected.
- The JWKS URL is set explicitly. There is no discovery. Required claims are `exp`, `iss`, `aud` and `sub`. `nbf` is checked when present. Leeway is 60 seconds.
- JWKS keys are cached for 600 seconds. The fetch has a 5-second timeout and a 64 KiB cap.
- Scope comes only from the mapping file. Scope claims inside the token are ignored. A claim that matches more than one entry gives no match.
- Web sign-in with OIDC is not available yet. The web UI uses pasted API tokens (see the [user guide](USER_GUIDE.md)).

## Known limitations

- Provider budgets are not described here, because the listed configuration does not define them.
- The per-process rate limits and the XSS risk on the browser token apply to every provider path. See the [user guide](USER_GUIDE.md#known-limitations).
