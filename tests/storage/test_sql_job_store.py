"""PostgreSQL coverage for jobs schema constraints, leasing and scope filters."""

import asyncio
import functools
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from rag_foundry_domain.documents import Scope
from rag_foundry_jobs.models import JobSpec, JobStatus, RetryPolicy
from rag_foundry_jobs.ports import JobError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_storage.sql.database import create_database
    from rag_foundry_storage.sql.job_store import SqlJobStore
    from rag_foundry_storage.sql.migrate import run_migrations
    from rag_foundry_storage.sql.uow import ensure_local_scope

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def run(coro_fn):
    @functools.wraps(coro_fn)
    def wrapper(*args, **kwargs):
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            return runner.run(coro_fn(*args, **kwargs))

    return wrapper


def _url():
    assert _URL
    return SecretStr(_URL)


@pytest.fixture(scope="module", autouse=True)
def migrated():
    run_migrations(_url(), "upgrade", "head")


@pytest.fixture(autouse=True)
def clean_jobs(migrated):
    """`claim` and `take_expired` are cross-scope, so leftover jobs from other tests would be claimed."""

    @run
    async def truncate():
        db = create_database(_url())
        try:
            async with db.sessionmaker() as session, session.begin():
                await session.execute(
                    text(
                        "TRUNCATE scout_seen_keys, scout_proposals, scout_findings, scout_runs, "
                        "job_events, job_schedules, jobs"
                    )
                )
        finally:
            await db.dispose()

    truncate()
    yield


def _scope() -> Scope:
    return Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))


def _spec(scope: Scope, key: str | None = None, *, run_at: datetime = _T0) -> JobSpec:
    return JobSpec(
        job_type="test_job",
        scope=scope,
        payload={"value": 1},
        idempotency_key=key or str(uuid.uuid4()),
        run_at=run_at,
        retry=RetryPolicy(max_attempts=3, backoff_s=5, backoff_factor=1, max_backoff_s=5),
    )


async def _store():
    db = create_database(_url())
    scope = _scope()
    await ensure_local_scope(db.uow, scope)
    return db, scope, SqlJobStore(db)


def test_migration_downgrade_and_reupgrade():
    run_migrations(_url(), "downgrade", "0014_response_cache")
    try:

        async def check_downgrade():
            db = create_database(_url())
            try:
                async with db.sessionmaker() as session:
                    version = await session.execute(text("SELECT version_num FROM alembic_version"))
                    assert version.scalar_one() == "0014_response_cache"
                    tables = await session.execute(
                        text("""SELECT count(*) FROM information_schema.tables
                        WHERE table_schema=current_schema() AND table_name IN ('jobs','job_events','job_schedules')""")
                    )
                    assert tables.scalar_one() == 0
            finally:
                await db.dispose()

        run(check_downgrade)
    finally:
        run_migrations(_url(), "upgrade", "head")


@run
async def test_schema_migration_and_scope_filtered_reads():
    db, scope, store = await _store()
    try:
        await store.insert_or_get(_spec(scope))
        other_scope = _scope()
        await ensure_local_scope(db.uow, other_scope)
        assert await store.get(str(uuid.uuid4()), scope) is None
        row = await store.insert_or_get(_spec(scope))
        assert await store.get(row.job_id, other_scope) is None
        async with db.sessionmaker() as session:
            result = await session.execute(text("SELECT version_num FROM alembic_version"))
            assert result.scalar_one() == "0028_index_planned_chunks"
            tables = await session.execute(
                text("""SELECT count(*) FROM information_schema.tables
                WHERE table_schema=current_schema() AND table_name IN ('jobs','job_events','job_schedules')""")
            )
            assert tables.scalar_one() == 3
    finally:
        await db.dispose()


@run
async def test_idempotent_insert_not_null_unique_and_scope_fk():
    db, scope, store = await _store()
    try:
        first = await store.insert_or_get(_spec(scope, "same"))
        second = await store.insert_or_get(_spec(scope, "same"))
        assert first.job_id == second.job_id
        async with db.sessionmaker() as session:
            with pytest.raises(IntegrityError):
                async with session.begin():
                    await session.execute(
                        text("""INSERT INTO jobs
                        (job_id,run_id,tenant_id,project_id,job_type,payload_json,status,attempt,max_attempts,
                         retry_json,idempotency_key,run_at,created_at,updated_at)
                        VALUES (:id,:run,:t,:p,'test_job','{}','queued',0,3,'{}',NULL,:at,:at,:at)"""),
                        {
                            "id": str(uuid.uuid4()),
                            "run": str(uuid.uuid4()),
                            "t": scope.tenant_id,
                            "p": scope.project_id,
                            "at": _T0,
                        },
                    )
            with pytest.raises(IntegrityError):
                async with session.begin():
                    await session.execute(
                        text("""INSERT INTO jobs
                        (job_id,run_id,tenant_id,project_id,job_type,payload_json,status,attempt,max_attempts,
                         retry_json,idempotency_key,run_at,created_at,updated_at)
                        VALUES (:id,:run,:t,:p,'test_job','{}','queued',0,3,'{}','same',:at,:at,:at)"""),
                        {
                            "id": str(uuid.uuid4()),
                            "run": str(uuid.uuid4()),
                            "t": scope.tenant_id,
                            "p": scope.project_id,
                            "at": _T0,
                        },
                    )
            with pytest.raises(IntegrityError):
                async with session.begin():
                    await session.execute(
                        text("""INSERT INTO jobs
                        (job_id,run_id,tenant_id,project_id,job_type,payload_json,status,attempt,max_attempts,
                         retry_json,idempotency_key,run_at,created_at,updated_at)
                        VALUES (:id,:run,:t,:p,'test_job','{}','queued',0,3,'{}','orphan',:at,:at,:at)"""),
                        {
                            "id": str(uuid.uuid4()),
                            "run": str(uuid.uuid4()),
                            "t": scope.tenant_id,
                            "p": str(uuid.uuid4()),
                            "at": _T0,
                        },
                    )
    finally:
        await db.dispose()


@run
async def test_parallel_claims_and_fencing_old_owner_finish():
    db, scope, store = await _store()
    try:
        await store.insert_or_get(_spec(scope, "claim-a"))
        await store.insert_or_get(_spec(scope, "claim-b"))
        claimed_a, claimed_b = await asyncio.gather(
            store.claim("worker-a", _T0, 1, 1), store.claim("worker-b", _T0, 1, 1)
        )
        ids = [job.job_id for job in claimed_a + claimed_b]
        assert len(ids) == 2 and len(set(ids)) == 2

        victim = claimed_a[0]
        expired = await store.take_expired(_T0 + timedelta(seconds=2), 10)
        assert any(job.job_id == victim.job_id and job.status is JobStatus.RETRY_WAIT for job in expired)
        assert (
            await store.finish(
                victim.job_id, scope, "worker-a", victim.attempt, _T0 + timedelta(seconds=2), status=JobStatus.SUCCEEDED
            )
            is False
        )
    finally:
        await db.dispose()


@run
async def test_take_expired_skips_locked_rows_atomically():
    db, scope, store = await _store()
    try:
        job = await store.insert_or_get(_spec(scope, "expire-lock"))
        claimed = (await store.claim("worker-a", _T0, 1, 1))[0]
        async with db.sessionmaker() as locker:
            async with locker.begin():
                await locker.execute(text("SELECT job_id FROM jobs WHERE job_id=:id FOR UPDATE"), {"id": job.job_id})
                assert await store.take_expired(_T0 + timedelta(seconds=2), 10) == []
        recovered = await store.take_expired(_T0 + timedelta(seconds=2), 10)
        assert [item.job_id for item in recovered] == [claimed.job_id]
        assert recovered[0].status is JobStatus.RETRY_WAIT
    finally:
        await db.dispose()


@run
async def test_heartbeat_lease_loss_and_cancel_queued_and_retry_wait():
    db, scope, store = await _store()
    try:
        queued = await store.insert_or_get(_spec(scope, "cancel-queued"))
        result = await store.request_cancel(queued.job_id, scope, _T0)
        assert result is not None and result.status is JobStatus.CANCELLED

        retrying = await store.insert_or_get(_spec(scope, "cancel-retry"))
        claim = (await store.claim("worker", _T0, 10, 1))[0]
        assert claim.job_id == retrying.job_id
        assert await store.heartbeat(claim.job_id, scope, "worker", _T0, 10) is False
        assert await store.schedule_retry(claim.job_id, scope, "worker", claim.attempt, _T0 + timedelta(seconds=5), _T0)
        result = await store.request_cancel(retrying.job_id, scope, _T0)
        assert result is not None and result.status is JobStatus.CANCELLED
        with pytest.raises(JobError) as exc:
            await store.heartbeat(claim.job_id, scope, "worker", _T0, 10)
        assert exc.value.code == "job_lease_lost"
    finally:
        await db.dispose()


@run
async def test_expired_lease_rejects_old_owner_heartbeat():
    db, scope, store = await _store()
    try:
        await store.insert_or_get(_spec(scope, "expired-heartbeat"))
        claimed = (await store.claim("worker-old", _T0, 1, 1))[0]
        after_expiry = _T0 + timedelta(seconds=2)
        await store.take_expired(after_expiry, 10)
        with pytest.raises(JobError) as exc:
            await store.heartbeat(claimed.job_id, scope, "worker-old", after_expiry, 10)
        assert exc.value.code == "job_lease_lost"
    finally:
        await db.dispose()


@run
async def test_cancel_running_keeps_running_and_heartbeat_reports_cancel():
    db, scope, store = await _store()
    try:
        job = await store.insert_or_get(_spec(scope, "cancel-running"))
        claimed = (await store.claim("worker", _T0, 10, 1))[0]
        result = await store.request_cancel(job.job_id, scope, _T0 + timedelta(seconds=1))
        assert result is not None and result.status is JobStatus.RUNNING
        assert await store.heartbeat(claimed.job_id, scope, "worker", _T0 + timedelta(seconds=2), 10) is True
    finally:
        await db.dispose()


@run
async def test_expired_lease_fails_when_attempts_are_exhausted():
    db, scope, store = await _store()
    try:
        job = await store.insert_or_get(_spec(scope, "exhausted-lease"))
        async with db.sessionmaker() as session, session.begin():
            await session.execute(text("UPDATE jobs SET max_attempts=1 WHERE job_id=:id"), {"id": job.job_id})
        await store.claim("worker", _T0, 1, 1)
        expired = await store.take_expired(_T0 + timedelta(seconds=2), 10)
        assert len(expired) == 1
        assert expired[0].status is JobStatus.FAILED
        assert expired[0].last_error_code == "job_lease_lost"
    finally:
        await db.dispose()


@run
async def test_recovered_job_rejects_old_owner_schedule_retry():
    db, scope, store = await _store()
    try:
        await store.insert_or_get(_spec(scope, "retry-after-recovery"))
        claimed = (await store.claim("worker-old", _T0, 1, 1))[0]
        recovered_at = _T0 + timedelta(seconds=2)
        await store.take_expired(recovered_at, 10)
        assert (
            await store.schedule_retry(
                claimed.job_id, scope, "worker-old", claimed.attempt, _T0 + timedelta(seconds=5), recovered_at
            )
            is False
        )
    finally:
        await db.dispose()


@run
async def test_claimed_job_mutation_with_wrong_scope_is_fenced():
    db, scope, store = await _store()
    try:
        job = await store.insert_or_get(_spec(scope, "wrong-scope-fence"))
        claimed = (await store.claim("worker", _T0, 10, 1))[0]
        other_scope = _scope()
        await ensure_local_scope(db.uow, other_scope)
        assert (
            await store.finish(
                job.job_id,
                other_scope,
                "worker",
                claimed.attempt,
                _T0 + timedelta(seconds=1),
                status=JobStatus.SUCCEEDED,
            )
            is False
        )
        stored = await store.get(job.job_id, scope)
        assert stored is not None and stored.status is JobStatus.RUNNING
    finally:
        await db.dispose()


@run
async def test_database_checks_reject_bad_status_and_free_text_error_code():
    db, scope, store = await _store()
    try:
        await store.insert_or_get(_spec(scope, "checks"))
        async with db.sessionmaker() as session:
            for status, code in (("not_a_status", None), ("queued", "free text error")):
                with pytest.raises(IntegrityError):
                    async with session.begin():
                        await session.execute(
                            text("""INSERT INTO jobs
                            (job_id,run_id,tenant_id,project_id,job_type,payload_json,status,attempt,max_attempts,
                             retry_json,idempotency_key,run_at,last_error_code,created_at,updated_at)
                            VALUES (:id,:run,:t,:p,'test_job','{}',:status,0,3,'{}',:key,:at,:code,:at,:at)"""),
                            {
                                "id": str(uuid.uuid4()),
                                "run": str(uuid.uuid4()),
                                "t": scope.tenant_id,
                                "p": scope.project_id,
                                "status": status,
                                "key": str(uuid.uuid4()),
                                "at": _T0,
                                "code": code,
                            },
                        )
    finally:
        await db.dispose()


@run
async def test_list_jobs_order_paging_and_scope_without_payload():
    db, scope, store = await _store()
    other = _scope()
    await ensure_local_scope(db.uow, other)
    try:
        ids = []
        for n in range(3):
            record = await store.insert_or_get(_spec(scope, f"list-{n}"), now=_T0 + timedelta(minutes=n))
            ids.append(record.job_id)
        await store.insert_or_get(_spec(other, "foreign"), now=_T0 + timedelta(minutes=9))
        rows = await store.list_jobs(scope, 10, None)
        assert [r.record.job_id for r in rows] == ids[::-1]
        assert {r.job_type for r in rows} == {"test_job"}
        page = await store.list_jobs(scope, 1, rows[0].record.created_at)
        assert [r.record.job_id for r in page] == [ids[1]]
        assert await store.list_jobs(scope, 10, _T0) == []
    finally:
        await db.dispose()


@run
async def test_list_recent_filters_type_scope_and_end_time():
    from rag_foundry_storage.sql.job_queue import SqlJobQueue

    db, scope, store = await _store()
    other = _scope()
    await ensure_local_scope(db.uow, other)
    try:
        queue = SqlJobQueue(store, lambda *_: None)

        async def add(sc, key, job_type, minutes):
            spec = _spec(sc, key).model_copy(update={"job_type": job_type})
            return (await store.insert_or_get(spec, now=_T0 + timedelta(minutes=minutes))).job_id

        waiting = await add(scope, "waiting", "index.build", 0)
        ended_early = await add(scope, "ended-early", "index.build", 1)
        ended_late = await add(scope, "ended-late", "extraction.run", 2)
        await add(scope, "other-type", "scout.run", 3)
        await add(other, "foreign", "index.build", 4)
        await store.request_cancel(ended_early, scope, _T0 + timedelta(minutes=10))
        await store.request_cancel(ended_late, scope, _T0 + timedelta(minutes=30))

        async def recent(limit):
            rows = await queue.list_recent(
                scope,
                job_types=("extraction.run", "index.build"),
                ended_since=_T0 + timedelta(minutes=20),
                limit=limit,
            )
            return [(r.record.job_id, r.job_type) for r in rows]

        # The active job comes first although it is older, so a small limit never drops it.
        assert await recent(10) == [(waiting, "index.build"), (ended_late, "extraction.run")]
        assert await recent(1) == [(waiting, "index.build")]
    finally:
        await db.dispose()


@run
async def test_queue_cancel_uses_injected_clock_and_falls_back():
    from rag_foundry_storage.sql.job_queue import SqlJobQueue

    db, scope, store = await _store()
    try:
        queue = SqlJobQueue(store, lambda *_: None, clock=lambda: _T0 + timedelta(hours=1))
        queued = await store.insert_or_get(_spec(scope, "q-cancel"), now=_T0)
        cancelled = await queue.cancel(queued.job_id, scope)
        assert cancelled.status is JobStatus.CANCELLED and cancelled.updated_at == _T0 + timedelta(hours=1)
        again = await queue.cancel(queued.job_id, scope)
        assert again.status is JobStatus.CANCELLED and again.updated_at == cancelled.updated_at

        running = await store.insert_or_get(_spec(scope, "r-cancel"), now=_T0)
        claimed = (await store.claim("worker", _T0, 10, 1))[0]
        assert claimed.job_id == running.job_id
        result = await queue.cancel(running.job_id, scope)
        assert result.status is JobStatus.RUNNING
        assert await store.heartbeat(running.job_id, scope, "worker", _T0 + timedelta(seconds=2), 10) is True
        async with db.sessionmaker() as session:
            flag = await session.execute(
                text("SELECT cancel_requested FROM jobs WHERE job_id=:id"), {"id": running.job_id}
            )
            assert flag.scalar_one() is True

        with pytest.raises(JobError) as exc:
            await queue.cancel(str(uuid.uuid4()), scope)
        assert exc.value.code == "job_not_found"
        with pytest.raises(JobError) as exc:
            await queue.cancel(queued.job_id, _scope())
        assert exc.value.code == "job_not_found"
    finally:
        await db.dispose()


@run
async def test_list_jobs_cursor_pages_through_identical_timestamps():
    db, scope, store = await _store()
    try:
        ids = [(await store.insert_or_get(_spec(scope, f"tie-{n}"), now=_T0)).job_id for n in range(5)]
        seen, before, before_id = [], None, None
        while True:
            page = await store.list_jobs(scope, 2, before, before_id)
            if not page:
                break
            seen += [r.record.job_id for r in page]
            before, before_id = page[-1].record.created_at, page[-1].record.job_id
        assert seen == sorted(ids, reverse=True)
        with pytest.raises(JobError):
            await store.list_jobs(scope, 2, None, ids[0])
    finally:
        await db.dispose()


async def _create(store, scope, cron="* * * * *", job_type="scout.run"):
    return await store.create_schedule(
        scope, job_type=job_type, cron=cron, payload={"value": 1}, next_fire_at=_T0 + timedelta(minutes=1)
    )


@run
async def test_create_schedule_upserts_per_scope_and_type_concurrently():
    db, scope, store = await _store()
    try:
        other = _scope()
        await ensure_local_scope(db.uow, other)
        first, second = await asyncio.gather(_create(store, scope), _create(store, scope, cron="0 * * * *"))
        assert first["schedule_id"] == second["schedule_id"]
        assert len(await store.list_schedules(scope)) == 1
        other_row = await _create(store, other)
        assert other_row["schedule_id"] != first["schedule_id"]
        assert len(await store.list_schedules(other)) == 1
        later = await _create(store, scope, cron="5 * * * *")
        assert later["cron"] == "5 * * * *" and later["schedule_id"] == first["schedule_id"]
    finally:
        await db.dispose()


@run
async def test_create_schedule_upsert_keeps_disabled():
    db, scope, store = await _store()
    try:
        row = await _create(store, scope)
        assert await store.disable_schedule(scope, row["schedule_id"])
        again = await _create(store, scope, cron="0 * * * *")
        assert again["schedule_id"] == row["schedule_id"] and again["enabled"] is False
        assert again["cron"] == "0 * * * *"
    finally:
        await db.dispose()


def test_migration_0022_dedupes_existing_schedules():
    run_migrations(_url(), "downgrade", "0021_auth")
    try:

        @run
        async def seed_and_check():
            db = create_database(_url())
            scope = _scope()
            try:
                await ensure_local_scope(db.uow, scope)
                ids = [str(uuid.uuid4()) for _ in range(3)]
                async with db.sessionmaker() as session, session.begin():
                    for index, schedule_id in enumerate(ids):
                        await session.execute(
                            text("""INSERT INTO job_schedules (schedule_id, tenant_id, project_id, job_type, cron,
                                payload_json, next_fire_at) VALUES (:id,:t,:p,'scout.run','* * * * *','{}',:at)"""),
                            {
                                "id": schedule_id,
                                "t": scope.tenant_id,
                                "p": scope.project_id,
                                "at": _T0 + timedelta(minutes=(1 if index == 2 else 5)),
                            },
                        )
                keep = ids[2]
                await asyncio.to_thread(run_migrations, _url(), "upgrade", "head")
                async with db.sessionmaker() as session:
                    result = await session.execute(
                        text("SELECT schedule_id FROM job_schedules WHERE tenant_id=:t AND project_id=:p"),
                        {"t": scope.tenant_id, "p": scope.project_id},
                    )
                    assert [str(row[0]) for row in result.all()] == [keep]
            finally:
                await db.dispose()

        seed_and_check()
    finally:
        run_migrations(_url(), "upgrade", "head")
