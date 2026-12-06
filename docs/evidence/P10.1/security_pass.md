# P10.1 security pass: evidence and findings

Date: 2026-12-06. Branch `p1/toolchain-and-skeleton`, not pushed. Status: done offline; history scan and CI pending push.

## Commands and results

Run by the orchestrator on 2026-12-06 (the test database password was random and only in the shell; it is not recorded here):

- `docker compose --profile test up -d --wait testdb` with `RAGF_TEST_DATABASE_URL=postgresql+psycopg://rag_foundry:<redacted>@127.0.0.1:55432/rag_foundry`
- `uv run pytest -m "security and db" -q` -> 21 passed, 4922 deselected
- `uv run pytest -m "security and not live" -q` (with testdb) -> 542 passed, 3 skipped, 4398 deselected
- `docker compose --profile test rm -sf testdb`
- `uv run pytest tests/security -q` -> 138 passed
- `uv run python scripts/security_checks.py secrets` -> scanned 1445 files, 75 findings, 75 baselined, 0 new secrets
- `uv run python scripts/security_checks.py history` -> skipped, gitleaks is not installed. With `--require` it exits 1. NOT VERIFIED.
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

| id | source | severity | status | owner decision |
|----|--------|----------|--------|----------------|
| F1 | pip-audit (P10.1-05): 30 advisories in `filelock==4.2.9` (fix 4.3.0), transitive via huggingface-hub from the `rag-foundry-providers` `visual` extra | HIGH | fixed | `uv lock --upgrade-package filelock` (4.2.9 -> 4.3.3); audit re-run exit 0 |
| F2 | spec/design (`apps/api/src/rag_foundry_api/auth.py`): no real authentication; one dev actor `local-dev`; production returns 401 `auth_not_configured` for all requests | MEDIUM | open | owner-assigned; planned P10.1b |
| F3 | spec/design (P9.4, P9.5 open items): requester != approver is not enforced for approvals (single dev actor `local-dev`) | MEDIUM | open | owner-assigned; planned P10.1b |
| F4 | owner action: the Anthropic key used for the P2.3 live run was shared in chat. It was never written to the repo (tree secret scan is clean). `docs/PROGRESS.md` asks the owner to revoke or rotate it; not confirmed done | MEDIUM | open | owner action |
| F5 | secret scan tooling (P10.1-05): detect-secrets 1.5.0 was last released 2024-05-06 (slow maintenance). The baseline is keyed by hashes of matched text, so editing prose that has secret-like words (for example task spec Results) needs a baseline refresh | LOW | open | none yet |

Sources checked and what they gave:

- Strict-xfail "finding:" tests in `tests/security` (P10.1-02, 03, 04): 0 xfails, so no findings.
- `gap` entries in `tests/security/tenant_routes.json`: 38 routes, 0 gaps.
- Audit ids: only the F1 advisories (all fixed). Now 0 Python and 0 npm advisories.
- Secret hits in the tree: 75 findings, all reviewed as false positives and baselined, 0 new.
- Secret hits in git history: not scanned (see gaps below).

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

- The gitleaks git-history scan has NOT run. There is no local binary. It runs only in the CI job `secret-scan`, and the branch is not pushed.
- The new CI jobs `security-tests`, `security-tests-windows`, `secret-scan` and `dependency-audit` have not run on GitHub.
- The live sandbox test `test_no_persistence_between_runs` has not run (owner-gated).
- Branch protection that makes the four jobs required checks is an owner action. It is not done.

## Verdict

No high findings open: yes, for everything scanned so far. The git-history scan and the CI jobs are still pending, so P10.1 is not marked fully done.
