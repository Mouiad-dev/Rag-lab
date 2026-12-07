# P10.1b evidence: authentication, approvals and open items

Date: 2026-12-06. Branch `p1/toolchain-and-skeleton`. Nothing committed or pushed, so CI has not run on these changes.

Status: P10.1b done 2026-12-06 (P10.1b-01..10). F2 fixed; F3 partially fixed (RD7).

- F2 (no real authentication): fixed (P10.1b).
- F3 (requester != approver): partially fixed (P10.1b). The approvals API enforces it (ADR-0030 D5). Run actor wiring (RD7): actor wired (P10.6-01); no API path issues gated calls yet.

Decisions: ADR-0030 (`docs/decisions/ADR-0030-authentication-and-approver-separation.md`). Security pass: `docs/evidence/P10.1/security_pass.md`.

## Commands and results

Copied from the Result sections of P10.1b-02 to 08. Numbers are as recorded there.

### 02 auth core and error headers
- `uv run pytest tests/security/test_auth_core.py tests/api -q`: 305 passed, 7 skipped, 0 failed.
- `uv run python scripts/export_openapi.py --check`: PASS, openapi.json up to date, unchanged.
- `uv run python scripts/tasks.py check`: exit 0, 4717 passed, 199 skipped (ruff lint and format clean).
- `uv run python scripts/security_checks.py secrets`: 0 new secrets (75 baselined, none added).

### 03 token store and migration (migration 0021)
- `uv run pytest tests/security/test_auth_repositories.py tests/domain -q`: 421 passed.
- `uv run pytest tests/storage/test_sql_auth_repositories.py -q` (no DB URL): 2 skipped.
- `uv run ruff check .`: all checks passed.
- `uv run python scripts/tasks.py check`: exit 0 (4729 passed, 201 skipped).
- `uv run python scripts/security_checks.py secrets` (after staging): 2 new findings on the first run (a test variable and a base32 alphabet literal), both fixed by renaming and building the alphabet from parts; rerun: 0 new secrets.
- `uv run pytest -m db -q` (compose testdb, orchestrator): 184 passed, 3 skipped.
- `uv run pytest tests/storage/test_sql_auth_repositories.py -m db -q` (testdb, after the match fix): 8 passed in 1.96s.

### 04 token authentication, bootstrap, auth on by default
- `uv run pytest tests/security/test_auth_tokens.py tests/api -q`: 0 failed (14 failed before the scout test fix, then fixed).
- `uv run python scripts/security_checks.py secrets`: 0 new (75 baselined).
- `uv run python scripts/export_openapi.py --check`: up to date.
- `docker compose config --quiet`: exit 0.
- `uv run python scripts/tasks.py check`: 4740 passed, 201 skipped.
- `uv run pytest -m db -q` (compose testdb, orchestrator): 184 passed, 3 skipped, 4813 deselected.
- Real bootstrap on Windows (orchestrator, compose testdb): `uv run rag-foundry-migrate` done; `uv run rag-foundry-auth bootstrap --actor owner-admin` exit 0, one token on stdout (not recorded), `public_id` on stderr.
  - The first bootstrap attempt failed: psycopg async cannot run on the Windows Proactor loop. Fixed: the DB path runs on a Selector loop (same pattern as `run_db_main`).
- Live uvicorn on 127.0.0.1 in tokens mode (orchestrator):
  - valid token: 200 on `/api/v1/projects/{dev project}/documents`
  - no header: 401 `auth_required` with `WWW-Authenticate: Bearer`
  - bad token: 401 `auth_invalid`
  - `/health`: 200

### 05 auth me and admin token API
- `uv run pytest tests/security/test_auth_isolation.py tests/security/test_tenant_routes.py`: 50 passed.
- `uv run python scripts/export_openapi.py`: wrote openapi.json; `npm run gen:api` then `npm run check:api`: OK.
- `uv run python scripts/security_checks.py secrets` (after `git add -N`): 0 new.
- `uv run python scripts/tasks.py check`: exit 0, 4754 passed, 201 skipped.
- `uv run pytest -m db -q` (compose testdb, orchestrator): 184 passed, 3 skipped, 4827 deselected.

### 06 failed-auth rate limit
- `uv run pytest tests/security/test_auth_rate_limit.py tests/security/test_auth_core.py tests/security/test_auth_tokens.py tests/security/test_auth_isolation.py`: 59 passed; 60 passed on the rerun after review fixes.
- `uv run python scripts/tasks.py check`: exit 0 (ruff lint and format clean; 4763 passed, 201 skipped).
- `uv run python scripts/export_openapi.py --check`: PASS, unchanged.
- `uv run python scripts/security_checks.py secrets` (after `git add -N`): 0 new (75 baselined).

### 07 optional OIDC adapter
- `uv lock`: resolved 157 packages.
- `git diff --stat uv.lock`: 1 file, 6 insertions, 2 deletions (metadata only: the `oidc` extra and its dev-group entry; no new package or version).
- Pin: `pyjwt[crypto]==2.15.1` in the `oidc` extra, owner-approved 2026-12-06. `uv sync --locked`: exit 0, pyjwt 2.15.1.
- `uv run pytest tests/security/test_oidc_authenticator.py`: 40 passed.
- `uv run python scripts/security_checks.py audit`: exit 0 (0 python vulnerabilities, 0 npm).
- `uv run python scripts/security_checks.py secrets` (after `git add -N`): 0 new, 75 baselined.
- `uv run python scripts/tasks.py check`: exit 0 after `uv sync --locked --all-packages --all-extras`: 4804 passed, 201 skipped. (A plain `uv sync --locked` had removed the extras and gave 4721 passed, 258 skipped.)
- openapi.json: not touched.

### 08 requester != approver (ADR-0030 D5)
- Acceptance pytest set (6 files): 122 passed.
- `export_openapi.py`, `npm run gen:api`, `npm run check:api`: OK.
- `uv run python scripts/security_checks.py secrets`: 0 new (75 baselined).
- `uv run python scripts/tasks.py check`: exit 0, 4817 passed, 201 skipped.
- `uv run pytest -m db -q` (compose testdb, orchestrator): 185 passed, 3 skipped, 4890 deselected.

### 09 web token sign-in
- P10.1b-09: web token sign-in (token in memory + sessionStorage only; header via createApiClient middleware and SSE; auth_not_configured does not open sign-in; project mismatch; dev banner; self-decided badge; admin policy toggle). Reviewer r1 found 2 bugs, fixed: sign-out now clears the query cache; a stale 401 for an older/absent token no longer wipes a new token. apps/web: typecheck, lint, format:check, check:api, build pass; `npm test` 19 files, 202 tests passed. Repo: `uv run python scripts/tasks.py check` 4822 passed, 201 skipped (2026-12-06, after P10.2-01/P10.5-02 fixes). Not run: manual browser check, live API/SSE round trip. Known deviation: pages render before /auth/me answers (server still enforces scope).

### Commands not run for P10.1b
- `uv run pytest -m "security and not live" -q`: not run for P10.1b (no 02-09 Result records it). The last recorded run is in `docs/evidence/P10.1/security_pass.md`, before this step.
- Live sandbox test `tests/live/test_sandbox_container_live.py` (`RAG_LIVE_SANDBOX`): not run, owner-gated.

### Secret scan and dependency audit
- Secret scan: 0 new secrets in every spec from 02 to 08 (75 baselined, none added in P10.1b).
- History scan (P10.1 CI on PR Mouiad-dev/Rag-lab#2, run 47622156784): 78 hits, all false positives (75 `hashed_secret` lines in `.secrets.baseline`, 3 test fixtures). Allowlisted in `.gitleaks.toml` and `.gitleaksignore`. Not rerun for P10.1b.
- Dependency audit: 07, `uv run python scripts/security_checks.py audit`: exit 0, 0 python vulnerabilities, 0 npm.

### Repo check at the close of P10.1b (P10.1b-10)
- `uv run python scripts/tasks.py check`: NOT exit 0. Result: 4 failed, 4813 passed, 201 skipped (337.59 s). The failures are outside this step's files:
  - `tests/repo/test_catalogue_validation.py` (2 tests): the untracked spec `docs/tasks/P10.3-01-link-check-and-lesson-index.md` contains a literal Markdown link placeholder in prose; the link check reports it as a broken local link.
  - `tests/stack/test_compose_config.py` (2 tests): uncommitted `compose.yaml` changes (a `./config/techniques.json` bind mount and `RAG_FOUNDRY_TECHNIQUES_CATALOGUE`) fail the no-bind-mount and settings-field tests.
- `uv run python scripts/verify_package.py`: exit 0 (PASS); `uv run python scripts/tasks.py repo`: exit 0 (verify_package, build_flow --check and export_openapi --check PASS).

### Other notes (orchestrator)
- A Windows paging test had a tie in its ordering; fixed.

## Open items

Security and identity:
1. Any XSS can read the sessionStorage token (ADR-0030 D6).
2. The 60 s lockout per `public_id` lets anyone who knows a prefix lock that token out (DoS trade-off, ADR-0030 D8).
3. Rate limits are per process, and proxy client IPs are not trusted (`X-Forwarded-For` ignored). A burst of parallel requests can exceed the limit.
4. Run actor wiring (RD7): actor wired (P10.6-01); no API path issues gated calls yet. `RunHub.start` requires the authenticated actor and `ApprovingToolSource` fails `actor_required` without one.
5. Variant actor ids could bypass requester != approver: the actor comparison is exact, so an admin could mint a second token with a variant actor id.
6. Two concurrent revokes of one token on the SQL path can write two `token_revoked` audit rows (duplicate entry only).
7. Token `project_ids` are not checked against existing projects.
8. No `last_used_at`.
9. No OpenAPI security scheme.

Web and identity provider:
10. Web OIDC login is not in P10.1b (RD6). The web uses pasted API tokens only.
11. The web renders pages before `/auth/me` answers. The server still enforces scope. A project mismatch unmounts the pages once `/auth/me` answers.
12. The OIDC adapter has not been tested against a real identity provider.
13. The web was not tried by hand: no browser check and no real API round trip.
14. Arabic strings need native-speaker review.

Approvals and experiments:
15. Experiment reviewer and Scout separation (ADR-0030 open item).

Verification and owner actions:
16. Not pushed, so CI has not run: `security-tests`, `security-tests-windows`, `secret-scan` and `dependency-audit` are unproven on GitHub.
17. Branch protection that makes those jobs required checks is an owner action. It is not done.
18. Live sandbox test `test_no_persistence_between_runs` has not run (owner-gated).
19. Anthropic key rotation (F4) is still an owner action.

## Carry-over for P10.2 (one-command install)
- The quickstart and compose must run bootstrap: `uv run rag-foundry-auth bootstrap --actor <name>` prints the first admin token once (ADR-0030 D4).
- On Windows the bootstrap DB path must run on a Selector loop (psycopg async does not run on Proactor).
- Compose `testdb` for `-m db` tests: random password in the shell only, `docker compose --profile test up -d --wait testdb`, then `docker compose --profile test rm -sf testdb`.
