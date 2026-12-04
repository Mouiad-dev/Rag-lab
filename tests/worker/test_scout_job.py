import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_providers.budget import BudgetedChatModel, RunBudget
from rag_foundry_providers.capabilities import Capabilities
from rag_foundry_providers.config import Endpoint, ProvidersConfig
from rag_foundry_providers.fake import ScriptedStructuredChat, fake_chat_profile
from rag_foundry_providers.ledger import RecordingChatModel, UsageLedger
from rag_foundry_scout.config import load_scout_config
from rag_foundry_scout.fake import FakeFetcher
from rag_foundry_scout.memory import InMemoryScoutStore
from rag_foundry_scout.models import Candidate, SourceRef
from rag_foundry_scout.ports import ScoutStoreError
from rag_foundry_techniques.catalogue import Catalogue
from rag_foundry_worker.jobs.memory import InMemoryJobEngine
from rag_foundry_worker.jobs.models import JobSpec, JobStatus, RetryPolicy
from rag_foundry_worker.jobs.ports import JobError
from rag_foundry_worker.jobs.registry import JobRegistry
from rag_foundry_worker.scout_job import (
    FEED_MIN_REQUEST_INTERVAL_SECONDS,
    ScoutJobHandler,
    ScoutJobRuntime,
    ScoutRunPayload,
    _load_model_selection,
    _make_fetchers,
)

SCOPE = Scope(
    tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f",
    project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f",
)
NOW = datetime(2026, 11, 30, tzinfo=UTC)
EXAMPLE_CONFIG = Path(__file__).resolve().parents[2] / "config" / "scout.example.json"


def _write_config(tmp_path, *, model_profile="__keep__"):
    raw = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    if model_profile != "__keep__":
        raw["model_profile"] = model_profile
    path = tmp_path / "scout.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    return path


def _runtime(config_path, *, fetchers=None, store=None, providers_path=None):
    return ScoutJobRuntime(
        scout_config_path=config_path,
        providers_config_path=providers_path,
        catalogue=Catalogue(schema_version=2, entries=(), allowed_plugin_kinds=()),
        store=store or InMemoryScoutStore(),
        fetchers=fetchers if fetchers is not None else (FakeFetcher(()),),
        clock=lambda: NOW,
    )


class Context:
    job_id = "job-1"
    run_id = "run-1"
    attempt = 1
    scope = SCOPE
    sandbox = None

    def __init__(self):
        self.cancelled = asyncio.Event()
        self.heartbeats = 0

    async def heartbeat(self):
        self.heartbeats += 1


class AllowScope:
    async def check(self, scope):
        return None


def _spec():
    return JobSpec(
        job_type="scout.run",
        scope=SCOPE,
        payload={"dry_run": True},
        idempotency_key="scout-run-1",
        run_at=NOW,
        retry=RetryPolicy(max_attempts=2, backoff_s=0, backoff_factor=1, max_backoff_s=0),
    )


def test_handler_is_registered_and_runs_on_in_memory_engine(tmp_path):
    config_path = _write_config(tmp_path, model_profile=None)

    async def run():
        store = InMemoryScoutStore()
        registry = JobRegistry()
        registry.register("scout.run", ScoutJobHandler(lambda _: _runtime(config_path, store=store)))
        engine = InMemoryJobEngine(registry, AllowScope(), lambda: NOW)
        queued = await engine.enqueue(_spec())
        stop = asyncio.Event()
        worker = asyncio.create_task(engine.run_worker(stop))
        try:
            for _ in range(100):
                record = await engine.get(queued.job_id, SCOPE)
                if record.status is JobStatus.SUCCEEDED:
                    break
                await asyncio.sleep(0.01)
            assert record.status is JobStatus.SUCCEEDED
            assert len(await store.list_runs(SCOPE)) == 1
        finally:
            stop.set()
            await worker

    asyncio.run(run())


def test_example_config_copy_with_note_loads_in_handler(tmp_path):
    config_path = _write_config(tmp_path)
    assert "_note" in json.loads(config_path.read_text(encoding="utf-8"))
    assert load_scout_config(config_path).model_profile == "local-chat"

    async def run():
        # The profile is set, so the handler gets past config loading and asks for providers.
        with pytest.raises(JobError) as error:
            await ScoutJobHandler(lambda _: _runtime(config_path)).run(Context(), ScoutRunPayload(dry_run=True))
        assert error.value.code == "scout_providers_config_missing"

    asyncio.run(run())


def test_completes_stores_report_and_calls_heartbeat(tmp_path):
    config_path = _write_config(tmp_path, model_profile=None)

    async def run():
        store = InMemoryScoutStore()
        context = Context()
        await ScoutJobHandler(lambda _: _runtime(config_path, store=store)).run(context, ScoutRunPayload(dry_run=True))
        reports = await store.list_runs(SCOPE)
        assert len(reports) == 1
        assert reports[0].stop_reason == "completed"
        assert reports[0].dry_run is True
        assert context.heartbeats == 1

    asyncio.run(run())


def test_null_profile_uses_keyword_digest(tmp_path):
    config_path = _write_config(tmp_path, model_profile=None)

    async def run():
        store = InMemoryScoutStore()
        await ScoutJobHandler(lambda _: _runtime(config_path, store=store)).run(
            Context(), ScoutRunPayload(dry_run=True)
        )
        report = (await store.list_runs(SCOPE))[0]
        assert report.counts["keyword_digest"] == 1

    asyncio.run(run())


def test_invalid_config_maps_to_scout_config_invalid(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")

    async def run():
        with pytest.raises(JobError) as error:
            await ScoutJobHandler(lambda _: _runtime(bad)).run(Context(), ScoutRunPayload(dry_run=True))
        assert error.value.code == "scout_config_invalid"
        assert error.value.retryable is False

    asyncio.run(run())


def test_precancelled_context_is_recorded_as_cancelled(tmp_path):
    config_path = _write_config(tmp_path, model_profile=None)

    async def run():
        store = InMemoryScoutStore()
        context = Context()
        context.cancelled.set()
        await ScoutJobHandler(lambda _: _runtime(config_path, store=store)).run(context, ScoutRunPayload(dry_run=True))
        assert (await store.list_runs(SCOPE))[0].stop_reason == "cancelled"

    asyncio.run(run())


class BlockingFetcher:
    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def fetch(self, since, limit):
        self.started.set()
        await self.release.wait()
        return ()


def test_engine_cancel_while_fetching_records_cancelled(tmp_path):
    config_path = _write_config(tmp_path, model_profile=None)

    async def run():
        store = InMemoryScoutStore()
        fetcher = BlockingFetcher()
        registry = JobRegistry()
        registry.register(
            "scout.run",
            ScoutJobHandler(lambda _: _runtime(config_path, store=store, fetchers=(fetcher,))),
        )
        engine = InMemoryJobEngine(registry, AllowScope(), lambda: NOW)
        queued = await engine.enqueue(_spec())
        stop = asyncio.Event()
        worker = asyncio.create_task(engine.run_worker(stop))
        try:
            await asyncio.wait_for(fetcher.started.wait(), timeout=5)
            record = await engine.cancel(queued.job_id, SCOPE)
            assert record.status is JobStatus.CANCELLED
            assert (await engine.get(queued.job_id, SCOPE)).status is JobStatus.CANCELLED
            runs = await store.list_runs(SCOPE)
            assert len(runs) == 1
            assert runs[0].stop_reason == "cancelled"
        finally:
            stop.set()
            fetcher.release.set()
            await worker

    asyncio.run(run())


@pytest.mark.parametrize("payload", [{"dry_run": True, "unexpected": 1}, {"dry_run": True, "api_key": "x"}])
def test_payload_rejects_extra_or_secret_like_key(payload):
    registry = JobRegistry()
    registry.register("scout.run", ScoutJobHandler(lambda _: None))
    with pytest.raises(JobError) as error:
        registry.validate_payload("scout.run", payload)
    assert error.value.code in {"job_payload_invalid", "payload_secret_key"}


@pytest.mark.parametrize(
    "code",
    [
        "scout_config_invalid",
        "scout_profile_unknown",
        "scout_model_lacks_structured_output",
        "scout_providers_config_missing",
        "scout_failed_after_spend",
        "scout_store_failed",
        "scout_run_failed",
    ],
)
def test_all_scout_job_error_codes_are_registered(code):
    error = JobError(code)
    assert error.code == code
    assert code in JobError.CODES


def _structured_profile(profile_id):
    return fake_chat_profile(profile_id).model_copy(
        update={"capabilities": Capabilities(streaming=True, tool_calling=False, structured_output=True, local=True)}
    )


def _providers(profile, adapter="fake", base_url=None):
    return ProvidersConfig(
        schema_version=1,
        endpoints=(Endpoint(id="fake", adapter=adapter, base_url=base_url, local=True),),
        profiles=(profile,),
        stages={"scout": profile.id},
    )


def _scout_stub(profile):
    budget = type("Budget", (), {"max_usd_per_run": Decimal("2.0")})()
    return type("Config", (), {"model_profile": profile, "budget": budget})()


def test_unknown_profile_maps_to_scout_profile_unknown(tmp_path):
    providers_path = tmp_path / "providers.json"
    providers_path.write_text(_providers(fake_chat_profile("known")).model_dump_json(), encoding="utf-8")
    with pytest.raises(JobError) as error:
        _load_model_selection(providers_path, _scout_stub("missing"))
    assert error.value.code == "scout_profile_unknown"


def test_selected_profile_requires_providers_config():
    with pytest.raises(JobError) as error:
        _load_model_selection(None, _scout_stub("selected"))
    assert error.value.code == "scout_providers_config_missing"


def test_load_model_selection_success_binds_chat_and_budget(tmp_path):
    providers_path = tmp_path / "providers.json"
    # Only real structured-output adapters may declare the flag; building one makes no network call.
    providers = _providers(_structured_profile("selected"), adapter="ollama", base_url="http://localhost:11434")
    providers_path.write_text(providers.model_dump_json(), encoding="utf-8")
    chat, budget, ledger, selected = _load_model_selection(providers_path, _scout_stub("selected"))
    assert chat is not None
    assert selected == "selected"
    assert isinstance(budget, RunBudget)
    assert budget.max_usd == Decimal("2.0")
    assert ledger.totals().calls == 0


def test_profile_without_structured_output_fails_before_fetch(tmp_path):
    providers_path = tmp_path / "providers.json"
    providers_path.write_text(_providers(fake_chat_profile("local-chat")).model_dump_json(), encoding="utf-8")
    config_path = _write_config(tmp_path)

    class NeverFetch:
        async def fetch(self, since, limit):
            pytest.fail("fetch should not run without structured output")

    async def run():
        handler = ScoutJobHandler(
            lambda _: _runtime(config_path, fetchers=(NeverFetch(),), providers_path=providers_path)
        )
        with pytest.raises(JobError) as error:
            await handler.run(Context(), ScoutRunPayload(dry_run=True))
        assert error.value.code == "scout_model_lacks_structured_output"

    asyncio.run(run())


def test_make_fetchers_use_config_intervals_and_hosts(tmp_path):
    config = load_scout_config(_write_config(tmp_path))
    fetchers = _make_fetchers(config, lambda: NOW)
    clients = [fetcher.client for fetcher in fetchers]
    hosts = frozenset(config.allowed_outbound_domains)
    assert all(client.allowed_hosts == hosts for client in clients)
    assert clients[0].min_interval_s == config.sources.arxiv.min_request_interval_seconds == 3
    assert clients[1].min_interval_s == config.sources.github.min_request_interval_seconds
    assert clients[2].min_interval_s == FEED_MIN_REQUEST_INTERVAL_SECONDS > 0
    assert len({id(client) for client in clients}) == 3


class FailingFetcher:
    async def fetch(self, since, limit):
        raise RuntimeError("test failure")


def test_failure_before_model_call_is_retryable_on_first_attempt(tmp_path):
    config_path = _write_config(tmp_path, model_profile=None)

    async def run():
        with pytest.raises(JobError) as error:
            await ScoutJobHandler(lambda _: _runtime(config_path, fetchers=(FailingFetcher(),))).run(
                Context(), ScoutRunPayload(dry_run=True)
            )
        assert error.value.code == "scout_run_failed"
        assert error.value.retryable is True

    asyncio.run(run())


def test_failure_after_first_model_call_is_not_retryable(monkeypatch, tmp_path):
    import rag_foundry_worker.scout_job as module

    ledger = UsageLedger()
    budget = RunBudget(Decimal("1.00"))
    profile = _structured_profile("profile")
    scripted = ScriptedStructuredChat(profile, ["not-json"])
    chat = RecordingChatModel(BudgetedChatModel(scripted, budget, default_max_output_tokens=1200), ledger)
    monkeypatch.setattr(module, "_load_model_selection", lambda *args: (chat, budget, ledger, "profile"))
    config_path = _write_config(tmp_path, model_profile="profile")

    class FailingStore(InMemoryScoutStore):
        async def finish_run(self, *args, **kwargs):
            raise ScoutStoreError("store_failed")

    candidate = Candidate(
        source=SourceRef(url="https://example.org/item", retrieved_at=NOW, kind="fixture"),
        title="A candidate",
        summary="A short candidate summary",
    )

    async def run():
        with pytest.raises(JobError) as error:
            await ScoutJobHandler(
                lambda _: _runtime(config_path, fetchers=(FakeFetcher((candidate,)),), store=FailingStore())
            ).run(Context(), ScoutRunPayload(dry_run=True))
        assert error.value.code == "scout_failed_after_spend"
        assert error.value.retryable is False

    asyncio.run(run())


def test_attempt_two_is_not_retryable_before_spend(tmp_path):
    config_path = _write_config(tmp_path, model_profile=None)

    async def run():
        context = Context()
        context.attempt = 2
        with pytest.raises(JobError) as error:
            await ScoutJobHandler(lambda _: _runtime(config_path, fetchers=(FailingFetcher(),))).run(
                context, ScoutRunPayload(dry_run=True)
            )
        assert error.value.retryable is False

    asyncio.run(run())


def test_handler_declares_two_hour_timeout():
    assert ScoutJobHandler.timeout_s == 7200


def test_hung_scout_run_ends_job_timeout_and_run_is_cancelled(tmp_path):
    config_path = _write_config(tmp_path, model_profile=None)

    async def run():
        store = InMemoryScoutStore()
        fetcher = BlockingFetcher()
        handler = ScoutJobHandler(lambda _: _runtime(config_path, store=store, fetchers=(fetcher,)))
        handler.timeout_s = 0.05
        registry = JobRegistry()
        registry.register("scout.run", handler)
        engine = InMemoryJobEngine(registry, AllowScope(), lambda: NOW)
        once = RetryPolicy(max_attempts=1, backoff_s=0, backoff_factor=1, max_backoff_s=0)
        queued = await engine.enqueue(_spec().model_copy(update={"retry": once}))
        stop = asyncio.Event()
        worker = asyncio.create_task(engine.run_worker(stop))
        try:
            record = await engine.get(queued.job_id, SCOPE)
            for _ in range(300):
                record = await engine.get(queued.job_id, SCOPE)
                if record.status is JobStatus.FAILED:
                    break
                await asyncio.sleep(0.02)
            assert record.status is JobStatus.FAILED
            assert record.last_error_code == "job_timeout"
            runs = await store.list_runs(SCOPE)
            assert len(runs) == 1 and runs[0].stop_reason == "cancelled"
        finally:
            stop.set()
            fetcher.release.set()
            await worker

    asyncio.run(run())
