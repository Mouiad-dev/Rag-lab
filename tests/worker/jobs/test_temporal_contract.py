from __future__ import annotations

import asyncio
import os
import uuid

import pytest
from rag_foundry_sandbox import CredentialBroker, FakeSandbox
from rag_foundry_worker.jobs import contract
from rag_foundry_worker.jobs.contract import JOB_ENGINE_CHECKS, CapabilityMissing
from rag_foundry_worker.jobs.temporal import create_temporal_engine

pytestmark = pytest.mark.temporal


def test_temporal_job_engine_contract(tmp_path, monkeypatch) -> None:
    if os.environ.get("RAG_TEMPORAL_TESTS") != "1":
        pytest.skip("set RAG_TEMPORAL_TESTS=1 and RAG_TEMPORAL_ADDRESS to use an existing Temporal server")
    address = os.environ.get("RAG_TEMPORAL_ADDRESS")
    if not address:
        pytest.skip("RAG_TEMPORAL_TESTS=1 requires RAG_TEMPORAL_ADDRESS for an existing Temporal server")
    # A real server adds network round trips per step; the checks' logic is unchanged.
    monkeypatch.setattr(contract, "STEP_TIMEOUT_S", 3.0)

    async def run_checks() -> None:
        task_queue = f"rag-job-contract-{uuid.uuid4().hex}"
        sandbox_index = 0

        async def factory(registry, guard, clock, store):
            nonlocal sandbox_index
            sandbox_index += 1
            return await create_temporal_engine(
                registry,
                guard,
                clock,
                store,
                address=address,
                task_queue=task_queue,
                lease_timeout_s=30,
                sandbox=FakeSandbox(
                    tmp_path / f"sandbox-{sandbox_index}",
                    lambda *_: None,
                    CredentialBroker(frozenset()),
                ),
            )

        skipped = []
        for check in JOB_ENGINE_CHECKS:
            try:
                await check(factory)
            except CapabilityMissing as exc:
                skipped.append(f"{check.__name__}: {exc.capability}")
        return skipped

    skipped = asyncio.run(run_checks())
    if skipped:
        pytest.skip("Temporal contract checks skipped for missing capabilities: " + "; ".join(skipped))
