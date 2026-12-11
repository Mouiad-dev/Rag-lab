import asyncio

import pytest
from rag_foundry_jobs.ports import JobError
from rag_foundry_worker.jobs import temporal


def test_create_temporal_engine_ignores_process_env_address(monkeypatch):
    connects = []

    class FakeClient:
        @staticmethod
        async def connect(*args, **kwargs):
            connects.append((args, kwargs))
            return object()

    monkeypatch.setattr(temporal, "_TEMPORAL_ERROR", None)
    monkeypatch.setattr(temporal, "Client", FakeClient, raising=False)
    monkeypatch.setenv("RAG_TEMPORAL_ADDRESS", "fallback.local:7233")
    with pytest.raises(JobError) as info:
        asyncio.run(temporal.create_temporal_engine(object(), object(), lambda: None, address=None))
    assert info.value.code == "engine_unavailable"
    assert connects == []
