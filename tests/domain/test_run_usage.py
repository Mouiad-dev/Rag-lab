import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError
from rag_foundry_domain.run_usage import (
    NewRunUsage,
    NewRunUsageStep,
    NoMonthlyCap,
    month_start,
)
from rag_foundry_domain.run_usage_testing import RUN_USAGE_REPOSITORY_CHECKS, InMemoryRunUsageRepository
from rag_foundry_domain.testing import make_scope


def test_in_memory_repository_checks():
    async def factory():
        return InMemoryRunUsageRepository()

    for check in RUN_USAGE_REPOSITORY_CHECKS:
        asyncio.run(check(factory))


def test_model_validation_rejects_invalid_usage():
    base = dict(run_id="run-1", actor="actor", technique_id="T01", status="answered", question_preview="")
    with pytest.raises(ValidationError):
        NewRunUsage(**base, cost_usd=0.1)
    with pytest.raises(ValidationError):
        NewRunUsage(**{**base, "question_preview": "x" * 161})
    step = NewRunUsageStep(step="generating", input_tokens=0, output_tokens=0, cached_tokens=0)
    with pytest.raises(ValidationError):
        NewRunUsage(**base, steps=(step, step))
    with pytest.raises(ValidationError):
        NewRunUsageStep(step="other", input_tokens=0, output_tokens=0, cached_tokens=0, cost_usd=Decimal("NaN"))


def test_repository_rejects_naive_datetime():
    async def run():
        repo = InMemoryRunUsageRepository()
        new = NewRunUsage(run_id="run-1", actor="actor", technique_id="T01", status="answered", question_preview="")
        with pytest.raises(ValueError):
            await repo.record(
                make_scope(),
                new,
                datetime(2026, 1, 1),
            )

    asyncio.run(run())


def test_no_monthly_cap_and_month_start():
    assert asyncio.run(NoMonthlyCap().monthly_cap(None)) is None
    assert month_start(datetime(2026, 5, 17, 12, 34, tzinfo=UTC)) == datetime(2026, 5, 1, tzinfo=UTC)
