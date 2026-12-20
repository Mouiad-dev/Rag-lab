"""Inventory of security tests, selected by the `security` pytest marker.

Stdlib only. An entry in SECURITY_PATHS is a path prefix or an exact node id
(`file::name`), both POSIX and relative to the repository root.
"""

from __future__ import annotations

import re

SECURITY_PATHS: tuple[str, ...] = (
    "tests/security/",
    "tests/security/test_passwords.py",
    "tests/security/test_user_repositories.py",
    "tests/security/test_jwt_sessions.py",
    "tests/security/test_auth_cli_users.py",
    "tests/storage/test_sql_user_repositories.py",
    "tests/sandbox/",
    "tests/storage/test_sql_auth_repositories.py",
    "tests/api/test_approvals.py",
    "tests/domain/test_approval_requests.py",
    "tests/storage/test_sql_run_events_approvals.py",
    "tests/storage/test_sql_run_usage_repository.py",
    "tests/storage/test_sql_controls_repository.py",
    "tests/storage/test_sql_credentials_repository.py",
    "tests/api/test_usage_routes.py",
    "tests/tools/test_approval_gate.py",
    "tests/tools/test_tooling.py",
    "tests/tools/test_sql_spec.py",
    "tests/tools/test_sqlite_readonly.py",
    "tests/tools/test_postgres_readonly_db.py",
    "tests/tools/test_postgres_source_offline.py",
    "tests/stack/test_env_example.py",
    "tests/providers/test_key_status.py",
    "tests/live/test_sandbox_container_live.py",
    "tests/worker/jobs/test_memory_engine.py::test_recover_reaps_crashed_sandbox_before_retry",
)

SECURITY_NAME_PATTERN = re.compile(
    r"cross_tenant|other_tenant|wrong_tenant|tenant_isolation|other_scope|out_of_scope"
    r"|foreign|scope_mismatch|scope_comes_from_auth|stranger|scoped|isolat|rechecked"
    r"|injection|injected_(text|instruction|question|source|previous)|untrusted|hostile"
    r"|canar(y|ies)|secret|redact|leak"
)


def is_security(relpath: str, name: str) -> bool:
    """True when the test file/name belongs to the security inventory."""
    for entry in SECURITY_PATHS:
        if "::" in entry:
            if entry == f"{relpath}::{name}":
                return True
        elif relpath.startswith(entry):
            return True
    return SECURITY_NAME_PATTERN.search(name) is not None
