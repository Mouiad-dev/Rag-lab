"""Database-backed Postgres checkpointer resume coverage."""

import asyncio
import functools
import os
import sys
import uuid

import pytest
from pydantic import SecretStr
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import WorkflowError
from rag_foundry_workflows import GraphRunner, NodeResult, WorkflowLimits, postgres_checkpointer

_URL = os.environ.get("RAGF_TEST_DATABASE_URL")
try:
    import langgraph.checkpoint.postgres  # noqa: F401

    _EXTRA = True
except ImportError:  # the optional `postgres` extra of rag-foundry-workflows is not installed
    _EXTRA = False
pytestmark = [
    pytest.mark.db,
    pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set"),
    pytest.mark.skipif(not _EXTRA, reason="rag-foundry-workflows[postgres] extra is not installed"),
]


def run(coro_fn):
    @functools.wraps(coro_fn)
    def wrapper(*args, **kwargs):
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            return runner.run(coro_fn(*args, **kwargs))

    return wrapper


def test_postgres_checkpoint_resumes_on_new_connection() -> None:
    import psycopg
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from psycopg.conninfo import make_conninfo

    base_conninfo = _URL.replace("postgresql+psycopg://", "postgresql://", 1)
    schema = f"lgcp_{uuid.uuid4().hex}"
    with psycopg.connect(base_conninfo, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')

    scoped_conninfo = make_conninfo(base_conninfo, options=f"-csearch_path={schema}")
    counts = {"a": 0, "b": 0}
    scope = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
    run_id = str(uuid.uuid4())

    async def a(state, ctx):
        counts["a"] += 1
        return NodeResult(next="b")

    async def b(state, ctx):
        counts["b"] += 1
        if counts["b"] == 1:
            raise RuntimeError("simulated worker interruption")
        return NodeResult(next=None, output={"resumed": True})

    def graph(saver: object) -> GraphRunner:
        return GraphRunner("R29", "1.0.0", {"a": a, "b": b}, "a", WorkflowLimits(), saver)

    try:

        async def first_connection() -> None:
            async with postgres_checkpointer(SecretStr(scoped_conninfo)) as saver:
                assert isinstance(saver.serde, JsonPlusSerializer)
                assert saver.serde.pickle_fallback is False
                await graph(saver).run(scope, run_id=run_id, question="q?")

        with pytest.raises(WorkflowError) as info:
            run(first_connection)()
        assert info.value.code == "node_error"
        assert counts == {"a": 1, "b": 1}

        async def resume_on_new_connection():
            async with postgres_checkpointer(SecretStr(scoped_conninfo)) as saver:
                return await graph(saver).resume(scope, run_id=run_id)

        state = run(resume_on_new_connection)()
        assert (state.status, state.output) == ("completed", {"resumed": True})
        assert counts == {"a": 1, "b": 2}

        async def wrong_scope_on_new_connection() -> None:
            async with postgres_checkpointer(SecretStr(scoped_conninfo)) as saver:
                await graph(saver).resume(
                    Scope(tenant_id=str(uuid.uuid4()), project_id=scope.project_id),
                    run_id=run_id,
                )

        with pytest.raises(WorkflowError) as info:
            run(wrong_scope_on_new_connection)()
        assert info.value.code == "checkpoint_not_found"

        # No checkpoint row may hold a pickled value (pickle_fallback=False end to end).
        with psycopg.connect(scoped_conninfo, autocommit=True) as conn:
            for table in ("checkpoint_blobs", "checkpoint_writes"):
                stored = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                pickled = conn.execute(f"SELECT count(*) FROM {table} WHERE type = 'pickle'").fetchone()[0]
                assert pickled == 0, table
                assert table == "checkpoint_writes" or stored > 0
    finally:
        with psycopg.connect(base_conninfo, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')
