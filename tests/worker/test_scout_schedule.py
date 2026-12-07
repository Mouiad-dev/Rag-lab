import asyncio
import os
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from rag_foundry_core.settings import Settings, load_settings
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_jobs.ports import JobError
from rag_foundry_jobs.registry import JobRegistry
from rag_foundry_worker.jobs.temporal import TemporalJobEngine
from rag_foundry_worker.scout_job import ScoutRunPayload
from rag_foundry_worker.scout_schedule import ensure_scout_schedule


class ScheduleStore:
    def __init__(self):
        self.rows = []
        self.created = 0

    async def list_schedules(self, scope):
        return [row.copy() for row in self.rows]

    async def create_schedule(self, scope, *, job_type, cron, payload, next_fire_at):
        self.created += 1
        row = {
            "schedule_id": f"scout-{self.created}",
            "job_type": job_type,
            "cron": cron,
            "payload_json": payload,
            "enabled": True,
            "next_fire_at": next_fire_at,
        }
        self.rows.append(row)
        return row

    async def update_schedule(self, scope, schedule_id, *, job_type, cron, payload, next_fire_at, enabled):
        row = next(row for row in self.rows if row["schedule_id"] == schedule_id)
        row.update(job_type=job_type, cron=cron, payload_json=payload, next_fire_at=next_fire_at, enabled=enabled)
        return row

    async def delete_schedule(self, scope, schedule_id):
        self.rows = [row for row in self.rows if row["schedule_id"] != schedule_id]
        return True


def test_seed_twice_keeps_one_schedule_and_reenables_disabled():
    async def run():
        store = ScheduleStore()
        await ensure_scout_schedule("postgres", store, LOCAL_DEV_SCOPE, "0 6 * * 1")
        store.rows[0]["enabled"] = False
        await ensure_scout_schedule("postgres", store, LOCAL_DEV_SCOPE, "0 6 * * 1")
        assert len(store.rows) == 1
        assert store.rows[0]["enabled"] is True
        assert store.created == 1

    asyncio.run(run())


def test_changed_cron_updates_existing_schedule():
    async def run():
        store = ScheduleStore()
        await ensure_scout_schedule("postgres", store, LOCAL_DEV_SCOPE, "0 6 * * 1")
        await ensure_scout_schedule("postgres", store, LOCAL_DEV_SCOPE, "30 7 * * 2")
        assert len(store.rows) == 1
        assert store.rows[0]["cron"] == "30 7 * * 2"

    asyncio.run(run())


def test_bad_cron_is_a_safe_scout_config_error():
    with pytest.raises(JobError) as error:
        asyncio.run(ensure_scout_schedule("postgres", ScheduleStore(), LOCAL_DEV_SCOPE, "not cron"))
    assert error.value.code == "scout_config_invalid"


def test_schedule_setting_defaults_on_and_zero_disables(monkeypatch):
    assert Settings().scout_schedule_enabled is True
    monkeypatch.setenv("RAG_FOUNDRY_SCOUT_SCHEDULE", "0")
    assert load_settings().scout_schedule_enabled is False


@pytest.mark.parametrize("schedule_setting, config_enabled", [(False, True), (True, False)])
def test_disabled_setting_or_config_does_not_seed(monkeypatch, schedule_setting, config_enabled):
    from types import SimpleNamespace

    from rag_foundry_worker import main as main_module

    calls = []

    async def seed(*args):
        calls.append(args)

    monkeypatch.setattr(main_module, "ensure_scout_schedule", seed)
    if schedule_setting:
        settings = Settings(scout_schedule_enabled=True)
    else:
        monkeypatch.setenv("RAG_FOUNDRY_SCOUT_SCHEDULE", "0")
        settings = load_settings()
    config = SimpleNamespace(enabled=config_enabled, schedule_cron="0 6 * * 1")
    asyncio.run(main_module._seed_scout_schedule_if_enabled(settings, config, object()))
    assert calls == []


def test_enabled_setting_and_config_seeds_exactly_once(monkeypatch):
    from types import SimpleNamespace

    from rag_foundry_worker import main as main_module

    calls = []

    async def seed(*args):
        calls.append(args)

    monkeypatch.setattr(main_module, "ensure_scout_schedule", seed)
    settings = Settings(scout_schedule_enabled=True)
    engine = object()
    config = SimpleNamespace(enabled=True, schedule_cron="0 6 * * 1")
    asyncio.run(main_module._seed_scout_schedule_if_enabled(settings, config, engine))
    assert calls == [("postgres", engine, LOCAL_DEV_SCOPE, "0 6 * * 1")]


def test_techniques_catalogue_setting_and_fallback(monkeypatch, tmp_path):
    from rag_foundry_techniques.catalogue_path import resolve_catalogue_path

    assert Settings().techniques_catalogue_path is None
    monkeypatch.setenv("RAG_FOUNDRY_TECHNIQUES_CATALOGUE", str(tmp_path / "t.json"))
    configured = load_settings().techniques_catalogue_path
    assert configured == tmp_path / "t.json"
    assert resolve_catalogue_path(configured) == tmp_path / "t.json"
    assert resolve_catalogue_path(None).name == "techniques.json"


def test_temporal_create_schedule_failure_is_job_store_unavailable():
    from rag_foundry_worker.jobs import temporal

    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")

    class Handler:
        payload_model = ScoutRunPayload

        async def run(self, ctx, payload):
            return None

    class Client:
        async def create_schedule(self, *_args, **_kwargs):
            raise RuntimeError("boom")

    registry = JobRegistry()
    registry.register("scout.run", Handler())
    engine = TemporalJobEngine(Client(), registry, object(), lambda: datetime(2026, 11, 30, tzinfo=UTC))
    with pytest.raises(JobError) as error:
        asyncio.run(ensure_scout_schedule("temporal", engine, LOCAL_DEV_SCOPE, "0 6 * * 1"))
    assert error.value.code == "job_store_unavailable"


def test_temporal_schedule_already_exists_is_idempotent():
    from rag_foundry_worker.jobs import temporal

    if temporal._TEMPORAL_ERROR is not None:
        pytest.skip("temporalio optional extra is not installed")

    class Handler:
        payload_model = ScoutRunPayload

        async def run(self, ctx, payload):
            return None

    class Client:
        async def create_schedule(self, *_args, **_kwargs):
            raise temporal.ScheduleAlreadyRunningError()

        def get_schedule_handle(self, _schedule_id):
            async def update(_updater):
                return None

            return SimpleNamespace(update=update)

        async def list_schedules(self):
            async def empty():
                for item in ():
                    yield item

            return empty()

    registry = JobRegistry()
    registry.register("scout.run", Handler())
    engine = TemporalJobEngine(Client(), registry, object(), lambda: datetime(2026, 11, 30, tzinfo=UTC))
    result = asyncio.run(ensure_scout_schedule("temporal", engine, LOCAL_DEV_SCOPE, "0 6 * * 1"))
    assert result["schedule_id"].startswith("rag-schedule-")


_URL = os.environ.get("RAGF_TEST_DATABASE_URL")


@pytest.mark.db
@pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")
def test_postgres_seed_twice_leaves_one_row():
    from pydantic import SecretStr
    from rag_foundry_storage.sql.database import create_database, run_db_main
    from rag_foundry_storage.sql.job_store import SqlJobStore
    from rag_foundry_storage.sql.migrate import run_migrations
    from rag_foundry_storage.sql.uow import ensure_local_scope

    # Self-contained on a fresh database: migrate and seed the dev scope first.
    run_migrations(SecretStr(_URL), "upgrade", "head")

    async def seed_twice():
        database = create_database(SecretStr(_URL))
        await ensure_local_scope(database.uow, LOCAL_DEV_SCOPE)
        store = SqlJobStore(database)
        try:
            existing = [row for row in await store.list_schedules(LOCAL_DEV_SCOPE) if row["job_type"] == "scout.run"]
            for row in existing:
                await store.delete_schedule(LOCAL_DEV_SCOPE, row["schedule_id"])
            await ensure_scout_schedule("postgres", store, LOCAL_DEV_SCOPE, "0 6 * * 1")
            await ensure_scout_schedule("postgres", store, LOCAL_DEV_SCOPE, "0 6 * * 1")
            rows = [row for row in await store.list_schedules(LOCAL_DEV_SCOPE) if row["job_type"] == "scout.run"]
            assert len(rows) == 1
        finally:
            for row in await store.list_schedules(LOCAL_DEV_SCOPE):
                if row["job_type"] == "scout.run":
                    await store.delete_schedule(LOCAL_DEV_SCOPE, row["schedule_id"])
            await database.dispose()

    run_db_main(seed_twice())
