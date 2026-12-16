import asyncio

import pytest
from rag_foundry_domain.controls_testing import CONTROLS_REPOSITORY_CHECKS, InMemoryControlsRepository
from rag_foundry_domain.uow_adapters import per_call_controls
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory


@pytest.mark.parametrize("check", CONTROLS_REPOSITORY_CHECKS, ids=lambda c: c.__name__)
def test_in_memory_controls_repository(check):
    async def factory():
        return InMemoryControlsRepository()

    asyncio.run(check(factory))


@pytest.mark.parametrize("check", CONTROLS_REPOSITORY_CHECKS, ids=lambda c: c.__name__)
def test_per_call_controls_adapter(check):
    async def factory():
        return per_call_controls(InMemoryUnitOfWorkFactory(controls=InMemoryControlsRepository()))

    asyncio.run(check(factory))
