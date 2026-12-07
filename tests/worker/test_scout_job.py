import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_jobs.models import JobSpec, JobStatus, RetryPolicy
from rag_foundry_jobs.ports import JobError
from rag_foundry_jobs.registry import JobRegistry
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


# --- P10.6-03: the USD cap is per scheduled fire, across attempts -------------------------------------------


class Crash(BaseException):
    """Simulates a process or lease loss: nothing in the pipeline or handler catches it."""


def _paid_profile(price):
    return fake_chat_profile("paid").model_copy(
        update={
            "capabilities": Capabilities(streaming=True, tool_calling=False, structured_output=True, local=False),
            "cost_per_mtok_in": price,
            "cost_per_mtok_out": price,
        }
    )


class CrashingChat(ScriptedStructuredChat):
    def __init__(self, profile, responses, crash_on=()):
        super().__init__(profile, responses)
        self._crash_on = set(crash_on)
        self._calls = 0
        self.budget = None
        self.reserved_at_call = None

    async def complete(self, request):
        self._calls += 1
        if self.budget is not None:
            self.reserved_at_call = self.budget.snapshot().reserved_usd
        if self._calls in self._crash_on:
            raise Crash
        return await super().complete(request)


def _fire_candidates(count=2):
    return tuple(
        Candidate(
            source=SourceRef(url=f"https://example.org/item{i}", retrieved_at=NOW, kind="fixture"),
            title=f"A candidate {i}",
            summary="A short candidate summary",
        )
        for i in range(count)
    )


class FireHarness:
    """Runs attempts of one fire (same job_id, same store) with a fake model chosen per attempt."""

    PRICE = Decimal("200")

    def __init__(self, monkeypatch, tmp_path, profile=None):
        import rag_foundry_worker.scout_job as module

        self.store = InMemoryScoutStore()
        self.max_usd_seen = []
        self.budgets = []
        self.inners = []
        self.profile = profile or _paid_profile(self.PRICE)
        self.script = {"responses": ["not-json", "not-json"], "crash_on": ()}
        self.config_path = _write_config(tmp_path, model_profile="paid")
        self.cap = load_scout_config(self.config_path).budget.max_usd_per_run

        def select(path, config, max_usd=None):
            self.max_usd_seen.append(max_usd)
            budget = RunBudget(config.budget.max_usd_per_run if max_usd is None else max_usd)
            self.budgets.append(budget)
            ledger = UsageLedger()
            inner = CrashingChat(self.profile, self.script["responses"], self.script["crash_on"])
            inner.budget = budget
            self.inners.append(inner)
            chat = RecordingChatModel(BudgetedChatModel(inner, budget, default_max_output_tokens=1200), ledger)
            return chat, budget, ledger, "paid"

        monkeypatch.setattr(module, "_load_model_selection", select)

    async def attempt(self, attempt, *, crash_on_heartbeat=None, fail_on_heartbeat=None, job_id="fire-1"):
        context = Context()
        context.job_id = job_id
        context.attempt = attempt
        beats = 0

        async def heartbeat():
            nonlocal beats
            beats += 1
            if beats == crash_on_heartbeat:
                raise Crash
            if beats == fail_on_heartbeat:
                raise RuntimeError("boom")

        context.heartbeat = heartbeat
        runtime = _runtime(self.config_path, fetchers=(FakeFetcher(_fire_candidates()),), store=self.store)
        await ScoutJobHandler(lambda _: runtime).run(context, ScoutRunPayload(dry_run=True))

    async def status(self, job_id="fire-1"):
        import uuid

        run_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"rag-foundry/scout/{job_id}"))
        return await self.store.run_status(SCOPE, run_id)

    async def calibrate(self):
        """Set the config cap to w + s/2 (w: reserved by one paid call, s: spent by it) on throwaway fires."""
        real_store, real_script = self.store, self.script
        self.store = InMemoryScoutStore()
        self.script = {**real_script, "crash_on": (1,)}
        with pytest.raises(Crash):
            await self.attempt(1, job_id="probe-w")
        worst = self.inners[-1].reserved_at_call
        self.script = {**real_script, "crash_on": ()}
        with pytest.raises(Crash):
            await self.attempt(1, crash_on_heartbeat=2, job_id="probe-s")
        spent = self.budgets[-1].snapshot().spent_usd
        self.store, self.script = real_store, real_script
        self.max_usd_seen.clear()
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        raw["budget"]["max_usd_per_run"] = float(worst + spent / 2)
        self.config_path.write_text(json.dumps(raw), encoding="utf-8")
        self.cap = load_scout_config(self.config_path).budget.max_usd_per_run
        assert spent > 0 and worst > spent and worst <= self.cap < worst + spent
        return worst, spent


def test_crash_after_spend_leaves_attempt_two_only_the_remainder(monkeypatch, tmp_path):
    harness = FireHarness(monkeypatch, tmp_path)

    async def run():
        _, spent = await harness.calibrate()
        with pytest.raises(Crash):
            await harness.attempt(1, crash_on_heartbeat=2)
        status, usage = await harness.status()
        assert status == "running" and usage.usd == spent
        await harness.attempt(2)
        assert harness.max_usd_seen == [harness.cap, harness.cap - spent]
        reports = await harness.store.list_runs(SCOPE)
        assert len(reports) == 1  # one run row per fire
        assert reports[0].stop_reason == "cap_usd"
        assert reports[0].usage.usd == spent <= harness.cap
        assert reports[0].caps["max_usd_per_run"] == str(harness.cap)
        assert (await harness.status())[0] == "finished"

    asyncio.run(run())


def test_crash_during_paid_call_counts_the_full_remaining_cap(monkeypatch, tmp_path):
    harness = FireHarness(monkeypatch, tmp_path)
    harness.script = {"responses": ["not-json"], "crash_on": (1,)}

    async def run():
        with pytest.raises(Crash):
            await harness.attempt(1)
        status, usage = await harness.status()
        assert status == "running" and usage.usd == harness.cap
        harness.script = {"responses": ["not-json"], "crash_on": ()}
        await harness.attempt(2)
        assert harness.max_usd_seen == [harness.cap, Decimal("0")]
        reports = await harness.store.list_runs(SCOPE)
        assert len(reports) == 1 and reports[0].stop_reason == "cap_usd"
        assert reports[0].usage.usd == harness.cap  # attempt 2 spent nothing; fire total stays at the cap
        assert harness.budgets[1].snapshot().calls == 0

    asyncio.run(run())


def test_crash_during_local_call_leaves_the_full_cap(monkeypatch, tmp_path):
    harness = FireHarness(monkeypatch, tmp_path, profile=_structured_profile("paid"))
    harness.script = {"responses": ["not-json"], "crash_on": (1,)}

    async def run():
        with pytest.raises(Crash):
            await harness.attempt(1)
        status, usage = await harness.status()
        assert status == "running" and usage.usd == 0
        harness.script = {"responses": ["not-json", "not-json"], "crash_on": ()}
        await harness.attempt(2)
        assert harness.max_usd_seen == [harness.cap, harness.cap]
        assert len(await harness.store.list_runs(SCOPE)) == 1

    asyncio.run(run())


def test_finished_fire_is_not_run_again(monkeypatch, tmp_path):
    harness = FireHarness(monkeypatch, tmp_path)

    async def run():
        await harness.attempt(1)
        assert len(harness.max_usd_seen) == 1
        reports = await harness.store.list_runs(SCOPE)
        await harness.attempt(2)
        assert len(harness.max_usd_seen) == 1  # no model selection, no second run
        assert await harness.store.list_runs(SCOPE) == reports

    asyncio.run(run())


def test_distinct_fires_get_distinct_run_rows(monkeypatch, tmp_path):
    harness = FireHarness(monkeypatch, tmp_path)

    async def run():
        await harness.attempt(1, job_id="fire-a")
        await harness.attempt(1, job_id="fire-b")
        assert len(await harness.store.list_runs(SCOPE)) == 2
        assert harness.max_usd_seen == [harness.cap, harness.cap]

    asyncio.run(run())


def test_failed_before_spend_is_rerun_on_the_same_row(monkeypatch, tmp_path):
    harness = FireHarness(monkeypatch, tmp_path)

    async def run():
        runtime = _runtime(harness.config_path, fetchers=(FailingFetcher(),), store=harness.store)
        context = Context()
        context.job_id = "fire-1"
        with pytest.raises(JobError) as error:
            await ScoutJobHandler(lambda _: runtime).run(context, ScoutRunPayload(dry_run=True))
        assert error.value.code == "scout_run_failed" and error.value.retryable is True
        assert (await harness.status())[0] == "failed"
        await harness.attempt(2)
        reports = await harness.store.list_runs(SCOPE)
        assert len(reports) == 1 and reports[0].stop_reason != "failed"
        assert (await harness.status())[0] == "finished"

    asyncio.run(run())


def test_failed_after_spend_is_not_rerun(monkeypatch, tmp_path):
    harness = FireHarness(monkeypatch, tmp_path)

    async def run():
        with pytest.raises(JobError) as first:
            await harness.attempt(1, fail_on_heartbeat=2)
        assert first.value.code == "scout_failed_after_spend"
        status, usage = await harness.status()
        assert status == "failed" and usage.usd > 0
        calls = len(harness.max_usd_seen)
        with pytest.raises(JobError) as second:
            await harness.attempt(2)
        assert second.value.code == "scout_failed_after_spend" and second.value.retryable is False
        assert len(harness.max_usd_seen) == calls

    asyncio.run(run())


def test_prior_tokens_carry_into_the_fire_total(monkeypatch, tmp_path):
    harness = FireHarness(monkeypatch, tmp_path)

    async def run():
        with pytest.raises(Crash):
            await harness.attempt(1, crash_on_heartbeat=2)
        _, first = await harness.status()
        assert first.input_tokens > 0
        harness.script = {"responses": ["not-json", "not-json"], "crash_on": ()}
        await harness.attempt(2)
        report = (await harness.store.list_runs(SCOPE))[0]
        assert report.usage.input_tokens > first.input_tokens
        assert report.usage.usd >= first.usd

    asyncio.run(run())
