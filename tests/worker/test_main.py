import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager

import pytest
from pydantic import ValidationError
from rag_foundry_core.settings import Settings
from rag_foundry_worker.main import is_fresh, main


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    import os

    for k in list(os.environ):
        if k.upper().startswith("RAG_FOUNDRY_"):
            monkeypatch.delenv(k)


def test_once_returns_zero_and_logs(caplog):
    with caplog.at_level(logging.INFO, logger="rag_foundry_worker"):
        assert main(["--once"]) == 0
    assert "worker started env=dev" in caplog.text


def test_once_with_heartbeat_file_creates_it(tmp_path):
    hb = tmp_path / "hb"
    assert main(["--once", "--heartbeat-file", str(hb)]) == 0
    assert hb.exists()


def test_check_heartbeat_fresh(tmp_path, caplog):
    hb = tmp_path / "hb"
    hb.touch()
    with caplog.at_level(logging.INFO, logger="rag_foundry_worker"):
        assert main(["--check-heartbeat", str(hb)]) == 0
    assert "worker started" not in caplog.text


def test_check_heartbeat_missing(tmp_path):
    assert main(["--check-heartbeat", str(tmp_path / "nope")]) == 1


def test_check_heartbeat_stale(tmp_path):
    hb = tmp_path / "hb"
    hb.touch()
    old = time.time() - 3600
    os.utime(hb, (old, old))
    assert main(["--check-heartbeat", str(hb)]) == 1


def test_check_heartbeat_exclusive_with_once(tmp_path):
    with pytest.raises(SystemExit):
        main(["--check-heartbeat", str(tmp_path / "hb"), "--once"])


def test_check_heartbeat_exclusive_with_heartbeat_file(tmp_path):
    with pytest.raises(SystemExit):
        main(["--check-heartbeat", str(tmp_path / "hb"), "--heartbeat-file", str(tmp_path / "x")])


def test_is_fresh_allows_a_small_clock_difference_only(tmp_path):
    hb = tmp_path / "hb"
    hb.touch()
    mtime = hb.stat().st_mtime
    assert is_fresh(hb, 30, mtime - 0.02)
    assert not is_fresh(hb, 30, mtime - 5)
    assert not is_fresh(hb, 30, mtime + 31)


def test_check_heartbeat_future_mtime_is_stale(tmp_path):
    hb = tmp_path / "hb"
    hb.touch()
    future = time.time() + 3600
    os.utime(hb, (future, future))
    assert main(["--check-heartbeat", str(hb)]) == 1


def test_loop_writes_heartbeat(tmp_path, monkeypatch):
    from rag_foundry_storage.sql import database as database_module
    from rag_foundry_storage.sql.database import Database
    from rag_foundry_worker import main as main_module

    hb = tmp_path / "hb"
    hb.touch()
    old = time.time() - 3600
    os.utime(hb, (old, old))
    monkeypatch.setenv("RAG_FOUNDRY_DATABASE_URL", "postgresql+psycopg://worker:secret@localhost/jobs")
    monkeypatch.setenv("RAG_FOUNDRY_WORKER_POLL_SECONDS", "0.01")
    original_factory = database_module.create_async_engine
    engines = []

    def create_async_engine(url, **kwargs):
        engine = original_factory(url, **kwargs)
        engines.append(engine)
        return engine

    monkeypatch.setattr(database_module, "create_async_engine", create_async_engine)
    received = []

    class FakeEngine:
        async def run_worker(self, stop):
            await asyncio.sleep(0.03)
            stop.set()

    async def create_engine(*_args, **_kwargs):
        database = _args[1]
        assert isinstance(database, Database)
        received.append(database)
        return FakeEngine()

    monkeypatch.setattr(main_module, "_create_engine", create_engine)
    assert main(["--heartbeat-file", str(hb)]) == 0
    assert time.time() - hb.stat().st_mtime < 60
    assert len(received) == 1
    assert received[0].engine is engines[0]
    assert str(engines[0].url) == "postgresql+psycopg://worker:***@localhost/jobs"
    assert engines[0].sync_engine.hide_parameters


def test_invalid_settings_propagate(monkeypatch):
    monkeypatch.setenv("RAG_FOUNDRY_API_PORT", "not-a-port")
    with pytest.raises(ValidationError):
        main(["--once"])


def test_job_engine_settings_and_temporal_address_validation():
    assert Settings().job_engine == "postgres"
    assert Settings(job_engine="temporal", temporal_address="temporal.local:7233").job_engine == "temporal"
    with pytest.raises(ValidationError):
        Settings(job_engine="unknown")
    for address in ("user:secret@temporal.local:7233", "http://temporal.local:7233", "temporal.local:0"):
        with pytest.raises(ValidationError):
            Settings(temporal_address=address)


def test_missing_database_url_has_distinct_code(caplog):
    with caplog.at_level(logging.ERROR, logger="rag_foundry_worker"):
        assert main([]) == 2
    assert "code=database_url_missing" in caplog.text
    assert "canary-secret" not in caplog.text


def test_database_factory_error_does_not_log_canary_url(monkeypatch, caplog, capsys):
    from rag_foundry_storage.sql import database as database_module

    canary_url = "postgresql+psycopg://worker:canary-secret@localhost/jobs"
    monkeypatch.setenv("RAG_FOUNDRY_DATABASE_URL", canary_url)

    def fail_factory(url, **_kwargs):
        raise ConnectionError(f"unable to open {url}")

    monkeypatch.setattr(database_module, "create_async_engine", fail_factory)
    with caplog.at_level(logging.ERROR, logger="rag_foundry_worker"):
        assert main([]) == 2
    assert "code=engine_unavailable" in caplog.text
    assert "error=ConnectionError" in caplog.text
    captured = capsys.readouterr()
    assert "canary-secret" not in caplog.text
    assert "canary-secret" not in captured.out
    assert "canary-secret" not in captured.err


def test_temporal_without_address_returns_distinct_code(monkeypatch, caplog):
    monkeypatch.setenv("RAG_FOUNDRY_JOB_ENGINE", "temporal")
    monkeypatch.setenv("RAG_FOUNDRY_DATABASE_URL", "postgresql+psycopg://worker:secret@localhost/jobs")
    monkeypatch.setenv("RAG_TEMPORAL_ADDRESS", "fallback.local:7233")
    with caplog.at_level(logging.ERROR, logger="rag_foundry_worker"):
        assert main([]) == 2
    assert "code=temporal_address_missing" in caplog.text
    assert "error=JobError" in caplog.text


def test_temporal_without_extra_returns_engine_unavailable(monkeypatch, caplog):
    from rag_foundry_worker.jobs import temporal

    monkeypatch.setattr(temporal, "_TEMPORAL_ERROR", ModuleNotFoundError("temporalio", name="temporalio"))
    monkeypatch.setenv("RAG_FOUNDRY_JOB_ENGINE", "temporal")
    monkeypatch.setenv("RAG_FOUNDRY_TEMPORAL_ADDRESS", "temporal.local:7233")
    monkeypatch.setenv("RAG_FOUNDRY_DATABASE_URL", "postgresql+psycopg://worker:secret@localhost/jobs")
    with caplog.at_level(logging.ERROR, logger="rag_foundry_worker"):
        assert main([]) == 2
    assert "code=engine_unavailable" in caplog.text
    assert "secret" not in caplog.text


def test_create_engine_selects_postgres_and_passes_no_sandbox_by_default(monkeypatch):
    from rag_foundry_worker import main as main_module

    calls = {}

    class FakePostgresEngine:
        def __init__(self, *args, **kwargs):
            calls["args"] = args
            calls["kwargs"] = kwargs

    monkeypatch.setattr(main_module, "PostgresJobEngine", FakePostgresEngine)
    monkeypatch.setattr(main_module, "SqlScopeGuard", lambda _database: object())
    monkeypatch.setattr(main_module, "SqlJobStore", lambda _database: object())
    registry = object()
    engine = asyncio.run(main_module._create_engine(Settings(job_engine="postgres"), object(), registry))
    assert isinstance(engine, FakePostgresEngine)
    assert calls["args"][1] is registry
    assert calls["kwargs"]["sandbox"] is None


DIGEST = "sha256:" + "a" * 64
IMAGE = f"python:3.12-slim@{DIGEST}"


class FakeContainerSandbox:
    instances: list = []

    def __init__(self, image, *, root, broker, **kwargs):
        self.image = image
        self.root = root
        self.broker = broker
        FakeContainerSandbox.instances.append(self)


def test_create_engine_postgres_passes_built_sandbox(monkeypatch, tmp_path):
    from rag_foundry_worker import main as main_module

    FakeContainerSandbox.instances = []
    calls = {}

    class FakePostgresEngine:
        def __init__(self, *args, **kwargs):
            calls["kwargs"] = kwargs

    monkeypatch.setattr(main_module, "PostgresJobEngine", FakePostgresEngine)
    monkeypatch.setattr(main_module, "SqlScopeGuard", lambda _database: object())
    monkeypatch.setattr(main_module, "SqlJobStore", lambda _database: object())
    monkeypatch.setattr(main_module, "ContainerSandbox", FakeContainerSandbox)
    settings = Settings(sandbox_backend="docker", sandbox_image=IMAGE, sandbox_root=tmp_path / "sbx")
    asyncio.run(main_module._create_engine(settings, object(), object()))
    assert len(FakeContainerSandbox.instances) == 1
    fake = FakeContainerSandbox.instances[0]
    assert calls["kwargs"]["sandbox"] is fake
    assert fake.image == IMAGE
    assert fake.root == tmp_path / "sbx"


def test_create_engine_temporal_passes_built_sandbox(monkeypatch, tmp_path):
    from rag_foundry_worker import main as main_module
    from rag_foundry_worker.jobs import temporal

    FakeContainerSandbox.instances = []
    captured = {}

    async def fake_create(registry, guard, clock, **kwargs):
        captured.update(kwargs)
        return "engine"

    monkeypatch.setattr(temporal, "create_temporal_engine", fake_create)
    monkeypatch.setattr(main_module, "SqlScopeGuard", lambda _database: object())
    monkeypatch.setattr(main_module, "ContainerSandbox", FakeContainerSandbox)
    settings = Settings(
        job_engine="temporal",
        temporal_address="temporal.local:7233",
        sandbox_backend="docker",
        sandbox_image=IMAGE,
        sandbox_root=tmp_path / "sbx",
    )
    assert asyncio.run(main_module._create_engine(settings, object(), object())) == "engine"
    assert captured["sandbox"] is FakeContainerSandbox.instances[0]
    assert captured["address"] == "temporal.local:7233"


def test_sandbox_construction_error_maps_to_sandbox_not_configured(monkeypatch, tmp_path):
    from rag_foundry_jobs.ports import JobError
    from rag_foundry_sandbox.errors import SandboxError
    from rag_foundry_worker import main as main_module

    def failing(*_args, **_kwargs):
        raise SandboxError("backend_unavailable")

    monkeypatch.setattr(main_module, "ContainerSandbox", failing)
    monkeypatch.setattr(main_module, "SqlScopeGuard", lambda _database: object())
    settings = Settings(sandbox_backend="docker", sandbox_image=IMAGE, sandbox_root=tmp_path / "sbx")
    with pytest.raises(JobError) as info:
        asyncio.run(main_module._create_engine(settings, object(), object()))
    assert info.value.code == "sandbox_not_configured"
    assert "sha256" not in str(info.value)


def test_startup_logs_sandbox_backend_without_image(caplog):
    with caplog.at_level(logging.INFO, logger="rag_foundry_worker"):
        assert main(["--once"]) == 0
    assert "worker sandbox backend=none" in caplog.text
    assert "sandbox_not_configured" in caplog.text
    assert "sha256" not in caplog.text


def test_stop_event_ends_injected_engine_loop(monkeypatch, tmp_path):
    from rag_foundry_worker import main as main_module

    monkeypatch.setenv("RAG_FOUNDRY_DATABASE_URL", "postgresql+psycopg://worker:secret@localhost/jobs")
    calls = []

    class FakeEngine:
        async def run_worker(self, stop):
            calls.append("run")
            assert not stop.is_set()
            stop.set()

    async def create_engine(*_args, **_kwargs):
        return FakeEngine()

    monkeypatch.setattr(main_module, "_create_engine", create_engine)
    heartbeat = tmp_path / "worker.hb"
    assert main(["--heartbeat-file", str(heartbeat)]) == 0
    assert calls == ["run"]
    assert heartbeat.exists()


def test_cancelled_serve_sets_stop_and_drains_worker(monkeypatch):
    from rag_foundry_worker import main as main_module

    started = asyncio.Event()
    drained = asyncio.Event()
    stop_events = []

    @asynccontextmanager
    async def open_database(_url):
        yield object()

    class FakeEngine:
        async def run_worker(self, stop):
            stop_events.append(stop)
            started.set()
            await stop.wait()
            drained.set()

    async def create_engine(*_args, **_kwargs):
        return FakeEngine()

    monkeypatch.setattr(main_module, "open_database", open_database)
    monkeypatch.setattr(main_module, "_create_engine", create_engine)

    async def exercise():
        serving = asyncio.create_task(
            main_module._serve(Settings(database_url="postgresql+psycopg://worker:secret@localhost/jobs"), None)
        )
        await started.wait()
        serving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await serving

    asyncio.run(exercise())
    assert stop_events[0].is_set()
    assert drained.is_set()
