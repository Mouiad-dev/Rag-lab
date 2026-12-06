# ADR-0030: Authentication (API tokens, optional OIDC) and requester != approver

Date: 2026-12-06
Status: accepted

## Context
P10.1 findings F2 (no real authentication) and F3 (requester != approver not enforced) are in `docs/evidence/P10.1/security_pass.md`. Today `auth.py` gives one dev actor `local-dev` and refuses every prod request with 401. Constraints:
- Self-hosted. The local Ollama path needs zero paid keys and zero external identity providers.
- Scope comes only from authenticated context (PROJECT_ARCH §6, §12).
- No secrets in code, config, logs or traces.
Components: core settings, API auth and errors, domain/storage (migration 0021), web client, compose.

## Decision
- **D1 Authenticators.** An `Authenticator` protocol with a fixed chain:
  - The API token authenticator is registered in the app lifespan from `container.uow`. When there is no UoW the chain is empty and requests fail closed.
  - The OIDC JWT authenticator is optional, needs the `oidc` extra, and is off unless configured.
  - The dev authenticator runs only in `dev` mode.
  Bearer parsing: the scheme is case-insensitive `Bearer`, followed by exactly one credential, and the header is capped at 8 KiB. A credential matching `^ragf_[a-z2-7]{8}_[A-Za-z0-9_-]{43}$` goes to the token authenticator. Anything else goes to OIDC, if it is enabled. - owner, accepted 2026-12-06
- **D2 Token store.** Postgres `api_tokens` (migration 0021) stores the digest only, with a unique index on it. Lookup is one indexed equality query on the digest, then `hmac.compare_digest`; it is the only lookup without scope. Admin API:
  - create: the token is shown once
  - list: no secrets; only tokens whose `project_ids` are a subset of the caller's
  - revoke: any other token gives the same 404 as an unknown id
  Changes apply on the next request, with no restart. Creating a token while in dev mode is refused, so a dev-minted token cannot outlive dev mode. An in-memory repo serves offline tests. `auth_audit` records token create, revoke, bootstrap and policy changes. - owner, accepted 2026-12-06
- **D3** SHA-256 plus `hmac.compare_digest`, stdlib only. - owner, accepted 2026-12-06
- **D4 Default on.** `RAG_FOUNDRY_AUTH_MODE` defaults to `tokens`. `dev` must be set explicitly, and it is refused with `environment=prod`. Dev mode on a non-loopback host logs a warning. Responses:
  - no header: 401 `auth_required`
  - any presented but bad credential: 401 `auth_invalid`
  - no authenticator available: 401 `auth_not_configured`
  Every 401 sends `WWW-Authenticate: Bearer`. Bootstrap: `rag-foundry-auth bootstrap` prints the first admin token once. P10.2 impact: the quickstart and compose must run bootstrap. - owner, accepted 2026-12-06
- **D5 Self-approval.** Refused by default with 409 `approval_self_decision`. A project admin can allow it per project (`project_auth_policies`, audited). Self-decisions are always flagged (`self_decided`, web badge). - owner, accepted 2026-12-06
- **D6** `sessionStorage`. Open item: any XSS can read the token. - owner, accepted 2026-12-06
- **D7** `local-dev` is reserved for the dev actor. - owner, accepted 2026-12-06
- **D8 Failed-auth rate limiting.**
  - Only presented-but-invalid credentials (`auth_invalid`) count. `auth_required` and `auth_not_configured` never count.
  - Counters are per client IP and per token `public_id`, with bounded LRU memory.
  - Over the limit: 429 `auth_rate_limited` with `Retry-After`, and the same body whether the prefix exists or not.
  - Counters are per process, so N workers allow N times the limit. `X-Forwarded-For` is not trusted.
  - Trade-off (open item): a 60 s lockout per `public_id` lets anyone who knows a prefix lock that token out (DoS). - owner, accepted 2026-12-06
- **OIDC rules.**
  - Configured with an explicit `jwks_url`, `issuer` and `audience` (no discovery).
  - The algorithm allowlist defaults to RS256 and ES256. `none` and HS* are always rejected.
  - Claims required: `exp`, `iss`, `aud`, `sub`. `nbf` is checked when present; leeway is 60 s.
  - JWKS cache TTL is 600 s, with at most one unknown-`kid` refresh per 60 s.
  - The JWKS fetch has a 5 s timeout. The 64 KiB cap is enforced by streaming, and reading stops at the cap.
  - Scope comes only from the mapping file. A list-valued claim matches by membership. More than one matching entry means no match (fail closed). Scope claims in the token are ignored.
- **Dependency (owner-approved 2026-12-06).** `pyjwt[crypto]==2.15.1` in the new `oidc` extra of `rag-foundry-api`, installed by the root `dev` group as `rag-foundry-api[oidc]`. It is already in `uv.lock` through `mcp==1.30.0`, with `cryptography 50.0.2`.

## Owner answers to remaining decisions (accepted 2026-12-06, defaults as written)
- RD1 Dev-mode self-approval follows the project policy, so it is refused by default. `local-dev` is an admin in dev mode and can enable the policy (audited). - owner, accepted 2026-12-06
- RD2 Admin: tenant admin, limited to their own `project_ids`. An admin grants only subsets of those, sees and revokes only tokens within them, and cannot see other tenants. - owner, accepted 2026-12-06
- RD3 Tokens expire after 90 days by default, 365 at most; no token is non-expiring. Bootstrap can be run again by anyone with DB access. - owner, accepted 2026-12-06
- RD4 Rate limits: 10 failures per 60 s per IP, 5 per 60 s per `public_id`, a 60 s block, 10,000 keys. - owner, accepted 2026-12-06
- RD5 Bootstrap uses the `LOCAL_DEV_SCOPE` tenant and project by default. - owner, accepted 2026-12-06
- RD6 Web OIDC login (PKCE) is not in P10.1b. The web uses pasted API tokens only. - owner, accepted 2026-12-06
- RD7 Wiring an actor into API runs (`run_stream.py` `start_run` passes no actor) is not in P10.1b. It becomes a requirement for the step that routes gated tools through the API. - owner, accepted 2026-12-06

## Alternatives
- Token file: needs a restart to revoke and has no admin API.
- Passwords with Argon2 and sessions: a new dependency plus CSRF handling.
- JWT for our own tokens: cannot be revoked without a denylist.
- OIDC only: breaks the zero-identity-provider local path.
- Trusting a proxy header: unsafe.

## Consequences
- Migration 0021 adds `api_tokens`, `auth_audit` and `project_auth_policies`. Rollback: downgrade, and set `AUTH_MODE=dev` outside prod.
- Tests, scripts and the web dev flow that relied on the implicit dev default must set dev mode or use a token.
- F3 is only partly closed until RD7 is done; the approvals API enforces the rule.
- Open items: XSS can read the sessionStorage token; per-process limits and proxy IPs; the per-prefix lockout DoS; web OIDC; experiment reviewer and Scout separation; token `project_ids` not checked against existing projects; no `last_used_at`; no OpenAPI security scheme.

## Evidence
- Python docs for `secrets`, `hashlib`, `hmac`.
- PyJWT 2.15.1 docs; openapi-fetch 0.17.0 middleware docs (openapi-ts.dev); the httpx streaming docs. Specs 07 and 09 cite the URLs.
- The OWASP Password Storage Cheat Sheet is the rationale for D3.
