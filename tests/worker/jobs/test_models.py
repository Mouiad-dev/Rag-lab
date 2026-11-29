from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from rag_foundry_domain.documents import Scope
from rag_foundry_worker.jobs.models import MAX_PAYLOAD_BYTES, JobSpec, RetryPolicy

SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)


@pytest.mark.parametrize(
    ("policy", "attempt", "expected"),
    [
        (RetryPolicy(max_attempts=3, backoff_s=2, backoff_factor=3, max_backoff_s=20), 1, 2),
        (RetryPolicy(max_attempts=3, backoff_s=2, backoff_factor=3, max_backoff_s=20), 2, 6),
        (RetryPolicy(max_attempts=3, backoff_s=2, backoff_factor=3, max_backoff_s=20), 3, 18),
        (RetryPolicy(max_attempts=3, backoff_s=2, backoff_factor=3, max_backoff_s=10), 4, 10),
        (RetryPolicy(max_attempts=1, backoff_s=0, backoff_factor=1, max_backoff_s=0), 1, 0),
    ],
)
def test_next_delay_table(policy: RetryPolicy, attempt: int, expected: float) -> None:
    assert policy.next_delay(attempt) == expected


@pytest.mark.parametrize(
    "values",
    [
        {"max_attempts": 0},
        {"max_attempts": 11},
        {"backoff_s": -1},
        {"backoff_factor": 0},
        {"max_backoff_s": -1},
    ],
)
def test_retry_policy_bounds(values: dict) -> None:
    with pytest.raises(ValidationError):
        RetryPolicy(**values)


def test_payload_size_cap_is_in_utf8_bytes() -> None:
    spec = JobSpec(
        job_type="example",
        scope=SCOPE,
        payload={"value": "a" * (MAX_PAYLOAD_BYTES - 20)},
        idempotency_key="request-1",
        run_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert spec.payload["value"].startswith("a")
    with pytest.raises(ValidationError):
        JobSpec(
            job_type="example",
            scope=SCOPE,
            payload={"value": "a" * MAX_PAYLOAD_BYTES},
            idempotency_key="request-2",
            run_at=datetime(2026, 1, 1, tzinfo=UTC),
        )


def test_job_spec_is_frozen_and_rejects_extra_fields() -> None:
    spec = JobSpec(
        job_type="example",
        scope=SCOPE,
        payload={},
        idempotency_key="request-1",
        run_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    with pytest.raises(ValidationError):
        spec.job_type = "changed"
    with pytest.raises(ValidationError):
        JobSpec(
            job_type="example",
            scope=SCOPE,
            payload={},
            idempotency_key="request-2",
            run_at=datetime(2026, 1, 1, tzinfo=UTC),
            unexpected=True,
        )
