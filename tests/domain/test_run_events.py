import asyncio
from datetime import datetime

import pytest
from rag_foundry_domain.documents import new_id
from rag_foundry_domain.errors import RunEventError
from rag_foundry_domain.run_event_testing import (
    RUN_EVENT_REPOSITORY_CHECKS,
    InMemoryRunEventRepository,
    make_event,
)
from rag_foundry_domain.run_events import RunEventRepository, StoredRunEvent
from rag_foundry_domain.testing import make_scope


async def _factory():
    return InMemoryRunEventRepository()


@pytest.mark.parametrize("check", RUN_EVENT_REPOSITORY_CHECKS, ids=lambda check: check.__name__)
def test_in_memory_run_event_repository_checks(check):
    asyncio.run(check(_factory))


def test_implements_port():
    assert isinstance(InMemoryRunEventRepository(), RunEventRepository)


def test_error_codes():
    assert RunEventError("seq_conflict").code == "seq_conflict"
    with pytest.raises(ValueError):
        RunEventError("other")


def test_naive_datetime_and_bad_seq_rejected():
    repo = InMemoryRunEventRepository()
    scope = make_scope()
    with pytest.raises(ValueError):
        asyncio.run(repo.append(StoredRunEvent(scope, new_id(), 1, "t", datetime(2026, 1, 1), "{}")))
    with pytest.raises(ValueError):
        asyncio.run(repo.append(make_event(scope, new_id(), 0)))
