# P11.1 evidence: real login API

Status: done 2026-12-16 on branch `v1.2/calm-ui-and-login` (not pushed, no PR yet). Decision record: [ADR-0033](../../decisions/ADR-0033-username-password-login.md) (status still `proposed` in the file).

## What each spec delivered

- P11.1-00: roadmap entry and ADR-0033 (committed; no Result section filled).
- P11.1-01: Argon2id password service, password policy checks, dummy hash verification, temporary passwords, bundled common-password list (109 entries). `tests/security/test_passwords.py`: 10 passed.
- P11.1-02: domain user and refresh-token repositories, with test doubles.
- P11.1-03: SQL user repository and migration `0024_users_and_sessions`.
- P11.1-04: JWT session authenticator (HS256, `RAG_FOUNDRY_JWT_SECRET`), authenticator chain Token, JwtSession, OIDC; `display_name` in `AuthContext` and `/me`.
- P11.1-05: login, refresh and logout routes; review fixes (lost `mark_used` race logs a WARNING; log-safety test covers `/refresh` and `/logout`).
- P11.1-06: change own password (session only, CSRF, rate limited, other families revoked), must-change gate; optional `detail` object in the error envelope (`detail.reason`, set for `password_policy`).
- P11.1-07: admin users API (list, add, edit, reset, disable; project-scoped, audited, one-time temporary password, no self reset).
- P11.1-08: `rag-foundry-auth` user commands (create-user, reset-password, disable-user, bootstrap `--username`); password from prompt or stdin only; parser does not allow abbreviations.
- P11.1-09: this evidence file, PROGRESS and ADR-0033 updates, `.env.example` comment.

## Routes

- `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout` (P11.1-05).
- `POST /api/v1/auth/password` (P11.1-06).
- `/api/v1/admin/users*` (P11.1-07).
- `apps/api/openapi.json` and `apps/web/src/api/schema.d.ts` regenerated in P11.1-04 to P11.1-07; `export_openapi.py --check` passed after each.

## Migration, configuration and dependencies

- Migration: `0024_users_and_sessions` (P11.1-03).
- New env var: `RAG_FOUNDRY_JWT_SECRET` (optional; 32+ random bytes; generate locally, never commit). Unset means login is off (503). Placeholder only in `.env.example`.
- Dependencies: `argon2-cffi==25.1.0` and `pyjwt==2.15.1`, already pinned in `apps/api/pyproject.toml` before P11.1-01; no dependency or lockfile change in P11.1.

## Commands and results

Per-spec runs (from each spec's Result section; coder sandbox runs, not repeated here):

- P11.1-01: `uv run pytest tests/security/test_passwords.py -v`: 10 passed.
- P11.1-02: `uv run pytest tests/security/test_user_repositories.py tests/security/test_auth_repositories.py tests/domain -q`: 436 passed. Reviewer run of `uv run python scripts/tasks.py check` after P11.1-02: 5036 passed, 211 skipped.
- P11.1-03: `uv run pytest tests/security tests/domain -q`: 710 passed; `ruff check` on the changed files: clean. The `-m db` tests were not run by the coder.
- P11.1-04: `uv run pytest tests/security/test_jwt_sessions.py tests/security/test_auth_core.py tests/security/test_auth_tokens.py tests/security/test_auth_rate_limit.py tests/security/test_oidc_authenticator.py tests/core/test_settings.py -v`: 151 passed; `export_openapi.py --check`: PASS.
- P11.1-05: `uv run pytest tests/security/test_login.py tests/security/test_auth_isolation.py tests/security/test_tenant_routes.py tests/security/test_jwt_sessions.py -v`: 87 passed; `export_openapi.py --check`: PASS.
- P11.1-06: `uv run pytest tests/security/test_change_password.py tests/security/test_login.py tests/security/test_tenant_routes.py tests/security/test_auth_isolation.py tests/security/test_jwt_sessions.py -q`: 97 passed; `export_openapi.py --check`: PASS.
- P11.1-07: `uv run pytest tests/security/test_admin_users.py tests/security/test_auth_isolation.py tests/security/test_tenant_routes.py tests/security/test_change_password.py tests/security/test_login.py`: 91 passed (`test_admin_users.py` alone: 11 passed); `export_openapi.py --check`: PASS; `uv run ruff check .`: clean.
- P11.1-08: `uv run pytest tests/security/test_auth_cli_users.py tests/security/test_auth_tokens.py -q`: 32 passed; `ruff check .` and `ruff format --check .`: clean. An earlier `tests/security` run before review round 1: 358 passed.

Final runs on 2026-12-16 (orchestrator, after P11.1-08 commit f03310d):

- `uv run python scripts/tasks.py check`: exit 0; pytest 5145 passed, 214 skipped (9 min 6 s).
- `uv run pytest tests/security -q -p no:cacheprovider`: 362 passed.
- `uv run pytest -m db -q` on the compose testdb (`docker compose --profile test up -d --wait testdb`, then `RAGF_TEST_DATABASE_URL=... uv run pytest -m db -q`; testdb removed afterwards): 1 failed, 202 passed, 3 skipped. The failure is `tests/storage/test_sql_uow_db.py::test_read_only_uow_rejects_every_repository_write`: the domain `WRITE_METHODS` now include `run_usage` (`record`, `purge_before`) from P11.4-02, but the SQL run-usage repository arrives in P11.4-03 (migration 0025). Not a P11.1 defect; it must pass after P11.4-03.

Commits: P11.1-05 c5dcd50 (review fixes; route code in WIP commit e805c04), P11.1-06 7efd6fe, P11.1-07 84c6dfa, P11.1-08 f03310d. Commit SHAs for P11.1-00..04 are not recorded here; see `git log`.

Not run:

- A manual browser check of the login UI: the Calm login UI is P11.2, not P11.1.
- A `-m db` test for the CLI user commands: P11.1-08 tests use the in-memory store only.

## Deviations recorded in the specs

- The coder sandbox hit a `RecursionError` in `scripts/verify_package.py` while decoding the OpenAPI JSON (P11.1-02, P11.1-03, P11.1-05). The orchestrator's run of `tasks.py check` passed, so this is not reproduced in the final run.
- PowerShell blocked `npm.ps1` under its execution policy; `npm.cmd run gen:api` was used instead (P11.1-04, P11.1-05).
- P11.1-06: the error envelope had no `detail` field, so an optional one was added; the user row is found by username with a tenant check.
- P11.1-07 and P11.1-08 deviations are small choices listed in their Result sections (for example, `reset-password` also applies the password policy; `--actor` and `--days` defaults moved to the token path).

## Open items

From ADR-0033:

- Multi-tab refresh race: the web client must use single-flight refresh (P11.2).
- The failed-auth limiter is per process.
- Expired refresh-token rows are not purged yet.
- The bundled common-password list is small and self-written.

Added in P11.1:

- The username vs token-actor collision checks run in separate transactions, so a race can still share a name in SQL (needs a unique index or lock).
- No last-admin protection: one admin can demote or disable another (P11.2 or later).
- CLI user commands are tested only with the in-memory store (no `-m db` CLI test).
- `test_read_only_uow_rejects_every_repository_write` fails on compose testdb until P11.4-03 (see the final runs above).
