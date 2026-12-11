# P10.1 security pass: evidence and findings

Date: 2026-12-06. Branch `p1/toolchain-and-skeleton`, pushed; PR Mouiad-dev/Rag-lab#2. Status: history scan run (see below); CI rerun pending on the fix commit.

## Commands and results

Run by the orchestrator on 2026-12-06 (the test database password was random and only in the shell; it is not recorded here):

- `docker compose --profile test up -d --wait testdb` with `RAGF_TEST_DATABASE_URL=postgresql+psycopg://rag_foundry:<redacted>@127.0.0.1:55432/rag_foundry`
- `uv run pytest -m "security and db" -q` -> 21 passed, 4922 deselected
- `uv run pytest -m "security and not live" -q` (with testdb) -> 542 passed, 3 skipped, 4398 deselected
- `docker compose --profile test rm -sf testdb`
- `uv run pytest tests/security -q` -> 138 passed
- `uv run python scripts/security_checks.py secrets` -> scanned 1445 files, 75 findings, 75 baselined, 0 new secrets
- `uv run python scripts/security_checks.py history` -> locally skipped (no gitleaks); with `--require` exit 1.
- CI `secret-scan` on PR #2 (run 47622156784): gitleaks 8.30.1, 401 commits, `leaks found: 78`, job failed.
- Triage (orchestrator, local gitleaks 8.30.1 windows_x64, sha256 checked against the official checksums file, `--redact`, JSON report kept outside the repo): 75 hits are `hashed_secret` lines in `.secrets.baseline` (detect-secrets hashes, not secrets); 3 are test fixtures (a sample filter value in `tests/indexing/test_metadata_filter.py`, a SENTINEL marker in `tests/domain/test_runtime_settings.py`, an env var name in `tests/providers/test_pipeline_selection.py`). All false positives. Added `.gitleaks.toml` (extends defaults, skips `.secrets.baseline`) and `.gitleaksignore` (3 reviewed fingerprints). After: `gitleaks git --redact --exit-code 1 .` -> no leaks found; `security_checks.py history --require` (gitleaks on PATH) -> exit 0.
- `uv run python scripts/security_checks.py audit` (after the filelock fix, see F1) -> exit 0: "audit python: 88 packages, 0 vulnerabilities" and "audit npm: 0 vulnerable packages, 0 high/critical not allowlisted"
- `uv run python scripts/tasks.py check` (coder, no PYTEST_ADDOPTS) -> exit 0, 4691 passed, 199 skipped
- `uv run python scripts/tasks.py security` (coder, no testdb) -> exit 0, 521 passed, 23 skipped, 4346 deselected
- Live sandbox run (`RAG_LIVE_SANDBOX`, `tests/live/test_sandbox_container_live.py`) -> not run, owner-gated.

## Severity rules

- **high**: cross-tenant or cross-project read or write; a secret in the tree or history; a sandbox host, cross-run or persistence escape; injected content that changes tools, approvals or policy; a known vulnerability with CVSS >= 7 (or npm high/critical) in a runtime dependency.
- **medium**: a defense-in-depth gap with no shown exploit.
- **low**: hygiene.

## Findings register

Severities for F1 to F5 were set by the orchestrator or the owner, not by the coder.

P10.1b evidence and the open items for F2 and F3: [auth_and_approvals.md](../P10.1b/auth_and_approvals.md).

| id | source | severity | status | owner decision |
|----|--------|----------|--------|----------------|
| F1 | pip-audit (P10.1-05): 30 advisories in `filelock==4.2.9` (fix 4.3.0), transitive via huggingface-hub from the `rag-foundry-providers` `visual` extra | HIGH | fixed | `uv lock --upgrade-package filelock` (4.2.9 -> 4.3.3); audit re-run exit 0 |
| F2 | spec/design (`apps/api/src/rag_foundry_api/auth.py`): no real authentication; one dev actor `local-dev`; production returns 401 `auth_not_configured` for all requests | MEDIUM | fixed (P10.1b) | owner-assigned; P10.1b specs 02-07 acceptance passed |
| F3 | spec/design (P9.4, P9.5 open items): requester != approver is not enforced for approvals (single dev actor `local-dev`) | MEDIUM | fixed for API runs (P10.1b + P10.6-01) | approvals API enforces requester != approver (ADR-0030 D5); run actor wired by P10.6-01 (RD7); no API path issues gated calls yet |
| F4 | owner action: the Anthropic key used for the P2.3 live run was shared in chat. It was never written to the repo (tree secret scan is clean). `docs/PROGRESS.md` asks the owner to revoke or rotate it; not confirmed done | MEDIUM | open | owner action |
| F5 | secret scan tooling (P10.1-05): detect-secrets 1.5.0 was last released 2024-05-06 (slow maintenance). The baseline is keyed by hashes of matched text, so editing prose that has secret-like words (for example task spec Results) needs a baseline refresh | LOW | open | none yet |

Sources checked and what they gave:

- Strict-xfail "finding:" tests in `tests/security` (P10.1-02, 03, 04): 0 xfails, so no findings.
- `gap` entries in `tests/security/tenant_routes.json`: 38 routes, 0 gaps.
- Audit ids: only the F1 advisories (all fixed). Now 0 Python and 0 npm advisories.
- Secret hits in the tree: 75 findings, all reviewed as false positives and baselined, 0 new.
- Secret hits in git history: 78, all false positives (see Commands and results); 0 real.

## Isolation map summary

`tests/security/sandbox_isolation_map.json` has 4 categories. Counts are test ids per category; ids can repeat across categories.

| category | offline tests | live tests |
|----------|---------------|------------|
| host | 4 | 2 |
| cross_run | 1 | 1 |
| secrets | 4 | 1 |
| persistence | 7 | 2 |

Unique ids: 16 offline, 4 live (`test_isolation_properties`, `test_limits_and_timeout`, `test_no_persistence_between_runs`, `test_reap_run_removes_crash_leftovers`). The live tests have not been run.

## Verification gaps (not findings)

- CI has not yet rerun with `.gitleaks.toml` / `.gitleaksignore`; the local history scan with the same gitleaks version is clean.
- The new CI jobs `security-tests`, `security-tests-windows`, `secret-scan` and `dependency-audit` have not run on GitHub.
- The live sandbox test `test_no_persistence_between_runs` has not run (owner-gated).
- Branch protection that makes the four jobs required checks is an owner action. It is not done.

## Verdict

No high findings open: yes. The git-history scan found 0 real secrets. P10.1 is marked done once CI on PR #2 is green with the fix commit.
