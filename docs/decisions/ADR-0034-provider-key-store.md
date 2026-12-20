# ADR-0034: Encrypted provider key store

Date: 2026-12-20
Status: accepted (owner, 2026-12-20)

Owner decisions 2026-12-20: design accepted; `cryptography==50.0.2` as a direct dependency of packages/storage approved; no Base URL field approved (keys attach only to configured endpoints).

## Context

Admins need to save provider API keys from the web instead of editing the server environment. Keys are secrets: they must be encrypted at rest, never shown again, never logged, and never sent to a host the config does not name. The local Ollama path must keep working with no keys. ADR-0030 gives us the admin role, tenant scope and audit style.

| Roadmap step | Scope |
| --- | --- |
| P11.7 | Key store table, cipher, rotation command, `KeySource` port, credential API, free connection test, Files/Inbox pages |

## Decision

- **D1 Store.** Table `provider_credentials`, one row per (tenant, endpoint_id). `endpoint_id` must name an endpoint in the loaded providers config whose adapter takes a key (`anthropic`, `openai_compatible`). No free base URL is accepted from the UI; this stops SSRF and stops a key going to a host the config does not name. Columns: id, tenant_id, endpoint_id, name (1..80), key_id, nonce (12 bytes), ciphertext, last4 (null when the key is under 12 chars), created_by/at, updated_by/at, last_test_status (`ok`, `auth_failed`, `unreachable`, `failed`, `not_tested` or null), last_tested_at.
- **D2 Cipher.** AES-256-GCM (`cryptography` `AESGCM`; `cryptography==50.0.2` is a direct dependency of packages/storage). A new random 96-bit nonce on every encrypt. AAD is `rag-foundry/credential/v1|{tenant_id}|{credential_id}|{endpoint_id}|{key_id}`, so a ciphertext copied to another row or tenant fails to decrypt.
- **D3 Master key only from env or a secret store.** `RAG_FOUNDRY_SECRETS_KEY` (base64url of exactly 32 bytes), `RAG_FOUNDRY_SECRETS_KEY_ID` (default `k1`, `[a-z0-9-]{1,32}`), `RAG_FOUNDRY_SECRETS_PREVIOUS_KEYS` (`id:key,...`, decrypt only). All are `SecretStr`. If the key is unset, the store is off: credential routes return 503 `key_store_disabled`, and key resolution uses env only.
- **D4 Rotation.** Each row keeps its `key_id`. `rag-foundry-auth rotate-credentials` re-encrypts rows not under the current key id: open with the old-key-id AAD, seal with the new-key-id AAD and a new nonce. A pass returns `(rotated, unavailable)`. Rows it cannot open (unknown key id or decrypt failure) are skipped and counted, and paging goes on by id, so one bad row never blocks the rest. Each row update is safe against a concurrent change (row lock with `SKIP LOCKED`, or a conditional update on the old `key_id` and the `updated_at` seen). The CLI stops when a pass changes nothing, prints counts only, and exits non-zero when `unavailable > 0`. At run time a row that cannot be opened raises `credential_unavailable` for that endpoint; there is no silent fallback to env.
- **D5 Resolution order.** The store first (tenant of the request or job scope), then the env var named by `endpoint.api_key_env`. `packages/providers` gets a `KeySource` port and adapters accept an explicit `api_key: SecretStr`; model calls still go only through provider ports. First consumer: the worker Scout job (the API run path uses only local Ollama today).
- **D6 API.** `/api/v1/admin/credentials` (GET, POST, PATCH name or key, DELETE) and `POST /api/v1/admin/provider-endpoints/{endpoint_id}/test`. Admin only (403 `admin_required`), tenant from auth. Responses carry `has_key` and `last4` only. Validation errors never echo the key. A PATCH that replaces the key sets `last_test_status` to `not_tested` and clears `last_tested_at`, because an old test result does not apply to a new key.
- **D7 Audit.** `credential_audit` rows: created, renamed, key_replaced, deleted, tested, rotated; with actor, at, credential_id, endpoint_id. Rotation rows use actor `cli`. Never the key or last4.
- **D8 Test connection costs nothing.** Only model-list GETs: Ollama `GET /api/tags`, OpenAI-compatible `GET {base_url}/models`, Anthropic `GET /v1/models`. No redirects are followed; timeout 10 s; the provider body is never returned or logged; the result is a code only. If no free check exists, the status is `not_tested` ("Saved, not tested").
- **D9 No leaks.** Keys never appear in logs, traces, run events, error bodies, OpenAPI examples or the web bundle. The web sends a key once and clears the field.
- **D10 Tenant-wide.** Credentials belong to the tenant (a provider account is a tenant asset), not to a project.

## Consequences

- Every P11.7 spec cites one source for the table, cipher, master key, rotation, API and audit.
- A new direct dependency (`cryptography==50.0.2`) in packages/storage; the owner approved it.
- A lost master key makes stored keys unreadable; admins must save them again. Env keys still work.
- New tables (`provider_credentials`, `credential_audit`) need tenant-scope tests and migration up/down tests.

## Open items

- No "last used" time.
- No KMS/HSM.
- Previous keys stay in env until rotation finishes with `unavailable = 0`.
- Files and Inbox pages have no mockup; they are designed here in the Calm style.
