import asyncio

import pytest
from pydantic import ValidationError
from rag_foundry_domain import new_id
from rag_foundry_domain.page_sets import InMemoryPageSetRepository, NewPageSet
from rag_foundry_domain.testing import make_scope
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory


def _new(view_id: str | None = None, **over) -> NewPageSet:
    fields = {
        "extraction_view_id": view_id or new_id(),
        "geometry_scheme": "pdfium-cropbox-v1",
        "pdfium_version": "156.0.8076.0",
        "page_count": 3,
        "manifest_key": "page-sets/m.json",
        "manifest_sha256": "a" * 64,
    }
    return NewPageSet(**{**fields, **over})


def test_create_or_get_is_idempotent():
    async def body():
        repo, scope, new = InMemoryPageSetRepository(), make_scope(), _new()
        first = await repo.create_or_get(scope, new)
        second = await repo.create_or_get(scope, new)
        assert first == second and first.tenant_id == scope.tenant_id and first.project_id == scope.project_id
        assert await repo.find(scope, new.extraction_view_id, new.geometry_scheme) == first
        assert await repo.find(scope, new.extraction_view_id, "other-scheme") is None

    asyncio.run(body())


def test_find_is_scoped_by_project_and_tenant():
    async def body():
        repo, scope, new = InMemoryPageSetRepository(), make_scope(), _new()
        await repo.create_or_get(scope, new)
        other_project = scope.model_copy(update={"project_id": new_id()})
        other_tenant = scope.model_copy(update={"tenant_id": new_id()})
        for other in (other_project, other_tenant):
            assert await repo.find(other, new.extraction_view_id, new.geometry_scheme) is None

    asyncio.run(body())


def test_validation():
    with pytest.raises(ValidationError):
        _new(page_count=0)
    with pytest.raises(ValidationError):
        _new(manifest_sha256="A" * 64)
    with pytest.raises(ValidationError):
        _new(pdfium_version=156)


def test_unit_of_work_wiring_and_read_only_guard():
    async def body():
        factory, scope, new = InMemoryUnitOfWorkFactory(page_sets=InMemoryPageSetRepository()), make_scope(), _new()
        async with factory(read_only=True) as uow:
            with pytest.raises(RuntimeError, match="read-only"):
                await uow.page_sets.create_or_get(scope, new)
            assert await uow.page_sets.find(scope, new.extraction_view_id, new.geometry_scheme) is None
        async with factory() as uow:
            await uow.page_sets.create_or_get(scope, new)
            await uow.commit()
        async with factory(read_only=True) as uow:
            assert await uow.page_sets.find(scope, new.extraction_view_id, new.geometry_scheme) is not None

    asyncio.run(body())


def test_default_factory_rejects_unknown_view_as_not_found():
    from rag_foundry_domain.errors import NotFoundError

    async def body():
        factory, scope = InMemoryUnitOfWorkFactory(), make_scope()
        async with factory() as uow:
            with pytest.raises(NotFoundError):
                await uow.page_sets.create_or_get(scope, _new())

    asyncio.run(body())
