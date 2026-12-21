# P11.7 evidence: provider key store

Status: built on branch `v1.2/calm-ui-and-login` (not pushed, no PR yet). Decision record: [ADR-0034](../../decisions/ADR-0034-provider-key-store.md).

## Owner decisions 2026-12-20

- ADR-0034 accepted: tenant-wide encrypted key store, AES-256-GCM through `cryptography==50.0.2`.
- Master key from the environment: `RAG_FOUNDRY_SECRETS_KEY`, `RAG_FOUNDRY_SECRETS_KEY_ID`, `RAG_FOUNDRY_SECRETS_PREVIOUS_KEYS` (names only). A rotate CLI exists. The store is off when the master key is unset.
- No Base URL field.

## Commits (`git log --oneline bbe8883^..HEAD`, P11.7 only)

- 00 abab44d (ADR-0034), 01 aad7b40 (cipher), 02 135b651 (domain port and service), 03 dc3f19c (migration 0027, SQL repository), 04 020cd6b (provider KeySource), 05 a8ec915 (free probe), 06 fc23279 (credentials API), 07 3950293 (Test connection route), 08 1d805f4 (worker Scout keys, rotate CLI), 09a e8eb0e8 (For dev tabs), 09b 379b8c7 (redirects), 10 b6fbe26 (Keys tab), 11 fe9729a (Files overview route), 12 82a5234 (Files page), 13a 957856c (Inbox Approvals), 13b d570ce7 (Inbox Tasks), wiring fix fb90506.
- Spec commit bbe8883 (task specs 00..14). Other commits in that range (P11.6) are not part of P11.7.

## End-of-P11.7 check (results as reported by the orchestrator)

- `uv run python scripts/tasks.py check` at d570ce7: exit 1, 3 failed, 5512 passed, 227 skipped.
  - `tests/api/test_retrieval_preview.py::test_container_embedder_factory_is_local_and_budgeted` and `tests/api/test_runs.py::test_lifespan_disposes_database_once`: TypeError, `LocalRunner` got an unexpected keyword `secret_cipher`. Cause: the P11.7-06 container wiring; the API would have failed at startup with a database.
  - `tests/repo/test_layering.py::test_api_storage_import_is_confined_to_container`: `auth_cli` imported storage.
- Fixed in fb90506 (cipher and credentials moved to `AppContainer`; the CLI builds the cipher through `container.build_secret_cipher`).
- Rerun at fb90506: exit 0, 5515 passed, 227 skipped in 500 s.
- Web `npm.cmd test` at d570ce7: 45 files, 681 passed.
- The other commands listed in the spec (focused pytest list, typecheck, lint, format:check, check:api, test_web_ascii) were not run separately by this docs task; they are covered only as far as the full check above covers them.

## Not run

- `-m db`: not run (Docker cannot start). Migrations 0026 and 0027 have never run on Postgres. `tests/storage/test_sql_credentials_repository.py` and the other db tests are collected only.
- No live provider call was made. Test connection was tested only with mock transports.

## What was built

- Cipher: AES-256-GCM, random 12-byte nonce, AAD `tenant|credential|endpoint|key_id` (a `|` or an empty field is refused), previous keys looked up by id.
- Rotation CLI: rotates rows to the current key; loops until done; exit 1 when `unavailable`; config errors exit 2 without echoing values (commit 1d805f4 message).
- Admin credentials API: admin only, tenant scoped, 503 when the store is off, masked views, no key echo in 422 or logs, key replace resets the test status, rename audited, no-store headers.
- Test connection route: admin only; key from the body, the store or the environment; one free model-list GET; no UoW open during the probe; the result is recorded in a separate write; tenant B never uses or touches tenant A's row.
- Store-then-env: provider KeySource asks the store first, then the environment, only for factories that accept a key (Ollama and fake never ask). Tests: `tests/providers/test_key_source.py::test_source_key_is_sent_and_wins_over_environment`, `test_empty_source_falls_back_to_environment`; worker: `tests/worker/test_scout_job_keys.py::test_stored_key_is_used_for_tenant_a_and_never_tenant_b`.
- No plaintext: leak scans in the key-source and probe tests (`test_invalid_source_key_error_does_not_include_key`, `test_mapping_source_repr_hides_values`), no key echo in API responses and logs per the 06 and 07 specs. A database-row proof exists as `-m db` tests that were not run, so it is pending.

## Open items

- Test connection has no rate limit (admin only, free GET).
- Anthropic adapter sends `Authorization: Bearer`; Anthropic docs use `x-api-key`. Verify before the first live Anthropic run (`test_key_source.py` follows the current header).
- No "last used" field, the API run path still uses local models only, no KMS.
- To use the store the owner sets `RAG_FOUNDRY_SECRETS_KEY` (and the key id).
