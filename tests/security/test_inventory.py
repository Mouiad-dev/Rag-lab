from pathlib import Path

from inventory import SECURITY_PATHS, is_security

ROOT = Path(__file__).resolve().parents[2]


def test_prefix_entries_exist():
    for entry in SECURITY_PATHS:
        if "::" not in entry:
            assert (ROOT / entry).exists(), entry


def test_nodeid_entries_point_at_real_functions():
    for entry in SECURITY_PATHS:
        if "::" in entry:
            file, name = entry.split("::")
            assert f"def {name}(" in (ROOT / file).read_text(encoding="utf-8"), entry


def test_is_security_positive_cases():
    assert is_security("tests/sandbox/test_fake_sandbox.py", "test_cross_run_isolation")
    assert is_security("tests/api/test_approvals.py", "test_other_scope_and_unknown_are_identical_404")
    assert is_security(
        "tests/worker/jobs/test_memory_engine.py",
        "test_recover_reaps_crashed_sandbox_before_retry",
    )


def test_is_security_negative_case():
    assert not is_security(
        "tests/storage/test_sql_job_store.py",
        "test_queue_cancel_uses_injected_clock_and_falls_back",
    )
