"""PostgreSQL persistence checks for scoped Scout records."""

import asyncio
import os
import sys
import uuid

import pytest
from pydantic import SecretStr
from rag_foundry_domain import Scope
from rag_foundry_scout.contract import check_store
from rag_foundry_scout.ports import DecideOutcome, ScoutStoreError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
pytestmark = [pytest.mark.db, pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")]

if _URL:
    from rag_foundry_storage.sql.database import create_database
    from rag_foundry_storage.sql.migrate import run_migrations
    from rag_foundry_storage.sql.scout_store import SqlScoutStore
    from rag_foundry_storage.sql.uow import ensure_local_scope


def run(coro):
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        return runner.run(coro)


def _url():
    assert _URL
    return SecretStr(_URL)


@pytest.fixture(scope="module", autouse=True)
def migrated():
    run_migrations(_url(), "upgrade", "head")


def test_migration_up_down(migrated):
    run_migrations(_url(), "downgrade", "0015_jobs")
    run_migrations(_url(), "upgrade", "head")


_SCOPE = Scope(tenant_id="00000000-0000-4000-8000-000000000001", project_id="00000000-0000-4000-8000-000000000003")
_OTHER = Scope(tenant_id="00000000-0000-4000-8000-000000000002", project_id="00000000-0000-4000-8000-000000000004")


def with_store(scenario):
    """Run one scenario on one event loop with its own engine (an async engine is bound to its loop)."""

    async def main():
        db = create_database(_url())
        try:
            async with db.sessionmaker() as session, session.begin():
                await session.execute(
                    text("TRUNCATE scout_seen_keys, scout_proposals, scout_findings, scout_runs CASCADE")
                )
            await ensure_local_scope(db.uow, _SCOPE)
            await ensure_local_scope(db.uow, _OTHER)
            return await scenario(SqlScoutStore(db), _SCOPE)
        finally:
            await db.dispose()

    return run(main())


def test_sql_store_contract(migrated):
    async def scenario(store, _scope):
        await check_store(lambda: store)

    with_store(scenario)


def test_decide_has_one_winner(migrated):
    from rag_foundry_scout.contract import _finding, _proposal, _report

    async def scenario(store, scope):
        run_id = str(uuid.uuid4())
        await store.create_run(scope, run_id)
        proposal = _proposal(scope)
        report = _report(scope, run_id)
        await store.finish_run(scope, run_id, report, "", (_finding(scope),), (proposal,), {})
        outcomes = await asyncio.gather(
            *(
                store.decide(scope, proposal.proposal_id, "accepted", None, actor, report.finished_at)
                for actor in ("one", "two")
            )
        )
        assert outcomes.count(DecideOutcome.OK) == 1
        assert outcomes.count(DecideOutcome.ALREADY_DECIDED) + outcomes.count(DecideOutcome.LOST_RACE) == 1
        other = await store.decide(_OTHER, proposal.proposal_id, "accepted", None, "x", report.finished_at)
        assert other == DecideOutcome.NOT_FOUND
        assert await store.list_proposals(_OTHER) == () and await store.get_run(_OTHER, run_id) is None
        audit = await store.decision_audit(scope, proposal.proposal_id)
        assert audit is not None and audit.decision == "accepted"
        assert await store.decision_audit(_OTHER, proposal.proposal_id) is None

    with_store(scenario)


def test_schema_checks(migrated):
    from rag_foundry_scout.contract import _report

    async def scenario(store, scope):
        run_id = str(uuid.uuid4())
        await store.create_run(scope, run_id)
        with pytest.raises(ScoutStoreError) as caught:
            await store.finish_run(scope, run_id, _report(scope, run_id), "x" * 1_048_577, (), (), {})
        assert caught.value.code == "scout_store_invalid"
        # The failed finish_run rolled back atomically: still running, nothing else written.
        params = {"id": run_id, "t": scope.tenant_id, "p": scope.project_id}
        async with store._db.uow(read_only=True) as uow:
            session = uow.session
            row = (await session.execute(text("SELECT status FROM scout_runs WHERE run_id=:id"), params)).first()
            assert row is not None and row[0] == "running"
            for table in ("scout_findings", "scout_proposals"):
                count = await session.execute(text(f"SELECT count(*) FROM {table} WHERE run_id=:id"), params)
                assert count.scalar_one() == 0
            keys = await session.execute(
                text("SELECT count(*) FROM scout_seen_keys WHERE tenant_id=:t AND project_id=:p"), params
            )
            assert keys.scalar_one() == 0

        async def refused(sql: str, constraint: str) -> None:
            async with store._db.uow(read_only=False) as uow:
                with pytest.raises(IntegrityError) as bad:
                    await uow.session.execute(text(sql), params)
                    await uow.commit()
                assert constraint in str(bad.value)
                await uow.rollback()

        await refused(
            "UPDATE scout_runs SET status='bad' WHERE run_id=:id AND tenant_id=:t AND project_id=:p",
            "ck_scout_runs_status",
        )
        await refused(
            "UPDATE scout_runs SET stop_reason='Bad Reason' WHERE run_id=:id AND tenant_id=:t AND project_id=:p",
            "ck_scout_runs_stop_reason",
        )
        await refused(
            """INSERT INTO scout_proposals (proposal_id, tenant_id, project_id, run_id, finding_id, status,
                entry_json, claims_json, created_at)
            VALUES ('SP-XYZ', :t, :p, :id, 'f-x', 'proposed', '{}', '[]', now())""",
            "ck_scout_proposals_id",
        )

    with_store(scenario)


def _off_topic_run(store, scope, run_id):
    from rag_foundry_scout.contract import _finding, _report

    finding = _finding(scope, "finding-off").model_copy(update={"outcome": "off_topic"})

    async def go():
        await store.create_run(scope, run_id)
        await store.finish_run(scope, run_id, _report(scope, run_id), "", (finding,), (), {})

    return go()


async def _delete_off_topic(store):
    async with store._db.sessionmaker() as session, session.begin():
        await session.execute(text("DELETE FROM scout_findings WHERE outcome='off_topic'"))


def test_off_topic_finding_round_trips(migrated):
    async def scenario(store, scope):
        run_id = str(uuid.uuid4())
        try:
            await _off_topic_run(store, scope, run_id)
            async with store._db.uow(read_only=True) as uow:
                sql = text("SELECT outcome FROM scout_findings WHERE run_id=:id")
                row = (await uow.session.execute(sql, {"id": run_id})).first()
            assert row is not None and row[0] == "off_topic"
        finally:
            await _delete_off_topic(store)

    with_store(scenario)


def test_downgrade_to_0016_without_off_topic_rows_succeeds(migrated):
    async def scenario(store, _scope):
        await _delete_off_topic(store)

    with_store(scenario)
    run_migrations(_url(), "downgrade", "0016_scout")
    run_migrations(_url(), "upgrade", "head")


def test_downgrade_refuses_while_off_topic_rows_exist(migrated):
    async def insert(store, scope):
        await _off_topic_run(store, scope, str(uuid.uuid4()))

    async def cleanup(store, _scope):
        await _delete_off_topic(store)

    try:
        with_store(insert)
        with pytest.raises(Exception, match="off_topic findings exist"):
            run_migrations(_url(), "downgrade", "0016_scout")
    finally:
        with_store(cleanup)
        run_migrations(_url(), "upgrade", "head")


def test_usage_checkpoint_survives_for_a_running_fire(migrated):
    from decimal import Decimal

    from rag_foundry_scout.contract import _report
    from rag_foundry_scout.models import ScoutUsage

    async def scenario(store, scope):
        run_id = str(uuid.uuid4())
        assert await store.run_status(scope, run_id) == ("missing", None)
        await store.create_run(scope, run_id)
        assert await store.run_status(scope, run_id) == ("running", None)
        await store.checkpoint_usage(scope, run_id, ScoutUsage(input_tokens=5, output_tokens=6, usd=Decimal("1.25")))
        await store.checkpoint_usage(_OTHER, run_id, ScoutUsage(usd=Decimal("9")))
        status, usage = await store.run_status(scope, run_id)
        assert status == "running" and usage == ScoutUsage(input_tokens=5, output_tokens=6, usd=Decimal("1.25"))
        assert await store.run_status(_OTHER, run_id) == ("missing", None)
        await store.finish_run(scope, run_id, _report(scope, run_id), "", (), (), {})
        await store.checkpoint_usage(scope, run_id, ScoutUsage(usd=Decimal("9")))
        assert await store.run_status(scope, run_id) == ("finished", ScoutUsage())

    with_store(scenario)
