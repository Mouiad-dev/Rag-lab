"""SQL idempotency coverage for the experiment worker; requires the compose test DB."""

from contextlib import asynccontextmanager

import pytest
from rag_foundry_core.settings import load_settings
from rag_foundry_storage.sql.database import open_database
from rag_foundry_storage.sql.uow import ensure_local_scope

from tests.worker.test_experiment_run_job import _setup


@pytest.mark.db
def test_sql_experiment_run_job_records_one_readable_run(monkeypatch, tmp_path):
    async def run():
        settings = load_settings()
        if settings.database_url is None:
            pytest.skip("database_url is required for the compose test DB")
        async with open_database(settings.database_url) as database:
            scope, _dataset, _memory_rows, payload, handler = _setup(monkeypatch, tmp_path)
            runtime = await handler._runtime_factory(type("Context", (), {"scope": scope})())
            fake_uow = runtime.uow
            returned = []
            await ensure_local_scope(database.uow, scope)

            class UowWrapper:
                """Delegates to the real UoW but records what experiments.record returns."""

                def __init__(self, inner):
                    self._inner = inner

                @property
                def experiments(self):
                    return ExperimentProxy(self._inner.experiments)

                def __getattr__(self, name):
                    return getattr(self._inner, name)

            class ExperimentProxy:
                def __init__(self, repo):
                    self.repo = repo

                async def record(self, *args):
                    row = await self.repo.record(*args)
                    returned.append(row)
                    return row

            @asynccontextmanager
            async def sql_uow(*, read_only=False):
                if read_only:
                    async with fake_uow(read_only=True) as uow:
                        yield uow
                else:
                    async with database.uow() as uow:
                        yield UowWrapper(uow)

            runtime = runtime.__class__(
                uow=sql_uow,
                object_store=runtime.object_store,
                embedder=runtime.embedder,
                registry=runtime.registry,
                test_sets_dir=runtime.test_sets_dir,
                repo_root=runtime.repo_root,
            )

            async def runtime_factory(_ctx):
                return runtime

            handler._runtime_factory = runtime_factory
            ctx = type("Context", (), {"scope": scope})()
            await handler.run(ctx, payload)
            await handler.run(ctx, payload)
            assert len(returned) == 2
            assert returned[0].id == returned[1].id
            from rag_foundry_api.accuracy import summarize_record

            summary = summarize_record(returned[0])
            assert summary.run_id == returned[0].run_id

    import asyncio

    asyncio.run(run())
