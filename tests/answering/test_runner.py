import asyncio
import logging
import sys
from decimal import Decimal

import pytest
from _fixture import FACT_EN
from _lexical_embedder import LexicalTestEmbedder
from _qa import corpus_markdown
from _scripted_chat import ScriptedChatModel, cite_where
from _templates import seeded_prompt_store
from rag_foundry_answering.events import StageEvent
from rag_foundry_answering.runner import LocalRunner, ollama_model_factory, retry_policy
from rag_foundry_chunking import RecursiveChunker, RecursiveConfig
from rag_foundry_contracts.runs import RunRequest
from rag_foundry_domain.errors import IndexingError, PromptError, RunError, SettingsError
from rag_foundry_domain.index_testing import InMemoryIndexRepository
from rag_foundry_domain.indexing import IndexState, NewIndexVersion
from rag_foundry_domain.prompts import InMemoryPromptTemplateStore, PromptTemplate, PromptTemplateCache, prompt_sha256
from rag_foundry_domain.runtime_settings import RunSettings, RuntimeSettings
from rag_foundry_domain.settings_store import (
    InMemorySettingsOverrideRepository,
    NewSettingOverride,
    RuntimeSettingsService,
)
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_indexing import IndexService
from rag_foundry_ingestion.anchor_service import AnchorService
from rag_foundry_providers.adapters.ollama import OllamaChatModel
from rag_foundry_providers.budget import BudgetedChatModel, BudgetedEmbeddingModel, RunBudget
from rag_foundry_providers.config import Endpoint
from rag_foundry_providers.ledger import RecordingChatModel, RecordingEmbeddingModel, UsageLedger
from rag_foundry_providers.messages import ChatChunk
from rag_foundry_providers.resilience import ResilientChatModel, ResilientEmbeddingModel
from test_extraction_service import ingest, setup


def _run(coro):
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        return runner.run(coro)


@pytest.fixture
def built(tmp_path):
    async def create():
        from rag_foundry_domain.testing import make_scope

        scope = make_scope()
        extraction, intake, _spy, store, _docs, views, _scope = setup(tmp_path, scope)
        doc_id, version_id = await ingest(
            intake, scope, corpus_markdown().encode(), name="qa.md", media="text/markdown"
        )
        view = (await extraction.extract(scope, doc_id, version_id)).view
        index = InMemoryIndexRepository(views)
        anchors = AnchorService(store, InMemoryUnitOfWorkFactory(extractions=views), provider_namespace="test")
        chunker = RecursiveChunker(RecursiveConfig(chunk_size=300, chunk_overlap=40))
        index_uow = InMemoryUnitOfWorkFactory(extractions=views, indexes=index)
        version = await IndexService(store, index_uow, anchors).build(scope, (view.id,), chunker, LexicalTestEmbedder())

        class Env:
            pass

        env = Env()
        env.scope, env.index, env.anchors = scope, index, anchors
        return env, version

    return _run(create())


def _factory(chat, embed):
    def make(ledger, budget, _retry, _tokens):
        return RecordingChatModel(chat, ledger), RecordingEmbeddingModel(embed, ledger)

    return make


def _runner(*args, **kwargs):
    settings = kwargs.pop("settings", RuntimeSettingsService(RuntimeSettings()))
    prompts = kwargs.pop("prompts", seeded_prompt_store())
    uow = InMemoryUnitOfWorkFactory(indexes=args[0], settings=settings._repo, prompts=prompts)
    kwargs.setdefault("base", settings.base)
    runner = LocalRunner(uow, *args[1:], **kwargs)
    runner.test_uow = uow
    return runner


def test_runner_answers_r02_with_explicit_threshold(built):
    env, version = built
    chat, embed = ScriptedChatModel(cite_where(FACT_EN, FACT_EN)), LexicalTestEmbedder()
    runner = _runner(env.index, env.anchors, model_factory=_factory(chat, embed))
    response = _run(
        runner.run(env.scope, RunRequest(question="How often?", index_version_id=version.id, min_score=0.0))
    )
    assert response.status == "answered" and response.usage.model_calls == 2
    # read plan, retrieval read, usage write
    assert runner.test_uow.opened == 3 and runner.test_uow.open_now == 0


def test_unknown_embedding_threshold_abstains_before_calls(built):
    env, version = built
    embed = LexicalTestEmbedder()
    embed.profile = embed.profile.model_copy(update={"model": "unknown"})
    chat = ScriptedChatModel(lambda _request: ("answer [S1]", "stop"))
    with pytest.raises(RunError, match="abstention_threshold_unset"):
        _run(
            _runner(env.index, env.anchors, model_factory=_factory(chat, embed)).run(
                env.scope, RunRequest(question="Q", index_version_id=version.id)
            )
        )
    assert not chat.requests and not embed.calls


def test_default_concurrency_rejects_second_and_recovers(built):
    env, _version = built
    entered, release = asyncio.Event(), asyncio.Event()

    class BlockingChat(ScriptedChatModel):
        async def complete(self, request):
            self.requests.append(request)
            entered.set()
            await release.wait()
            return await super().complete(request)

    chat = BlockingChat(lambda _request: ("answer", "stop"))
    runner = _runner(env.index, env.anchors, model_factory=_factory(chat, LexicalTestEmbedder()))

    async def run():
        task = asyncio.create_task(runner.run(env.scope, RunRequest(question="Q", technique_id="R01")))
        await entered.wait()
        with pytest.raises(RunError, match="too_many_runs"):
            await runner.run(env.scope, RunRequest(question="Q", technique_id="R01"))
        release.set()
        await task
        assert await runner.run(env.scope, RunRequest(question="Q", technique_id="R01"))

    _run(run())


def test_timeout_releases_concurrency_slot(built):
    env, _version = built

    class BlockingChat(ScriptedChatModel):
        async def complete(self, request):
            self.requests.append(request)
            await asyncio.Event().wait()

    chat = BlockingChat(lambda _request: ("", "stop"))
    repository = InMemorySettingsOverrideRepository()
    _run(
        repository.append(
            NewSettingOverride(
                level="global",
                scope=None,
                key="run.deadline_s",
                value=0.05,
                created_by="test",
                reason="short deadline",
            )
        )
    )
    runner = _runner(
        env.index,
        env.anchors,
        model_factory=_factory(chat, LexicalTestEmbedder()),
        settings=RuntimeSettingsService(RuntimeSettings(), repo=repository),
    )

    async def run():
        with pytest.raises(RunError, match="run_timeout"):
            await runner.run(env.scope, RunRequest(question="Q", technique_id="R01"))
        with pytest.raises(RunError, match="run_timeout"):
            await runner.run(env.scope, RunRequest(question="Q", technique_id="R01"))

    _run(run())


def test_nonlocal_chat_rejected_before_calls(built):
    env, _version = built
    chat = ScriptedChatModel(lambda _request: ("answer", "stop"))
    chat.profile = chat.profile.model_copy(
        update={"capabilities": chat.profile.capabilities.model_copy(update={"local": False})}
    )
    runner = _runner(env.index, env.anchors, model_factory=_factory(chat, LexicalTestEmbedder()))
    # Paid gates come first (ADR-0037 D8); with them open, the local-only run path still refuses.
    _allow_paid(runner, env.scope)
    with pytest.raises(RunError, match="non_local_model"):
        _run(runner.run(env.scope, RunRequest(question="Q", technique_id="R01")))
    assert not chat.requests


def test_failed_index_version_rejected_before_embedding(built):
    env, version = built

    async def failed_version():
        # A ready version cannot be marked failed, so build a second version and fail it while building.
        new = NewIndexVersion(**{name: getattr(version, name) for name in NewIndexVersion.model_fields})
        building = await env.index.create_index_version(env.scope, new)
        return await env.index.mark_failed(env.scope, building.id)

    failed = _run(failed_version())
    version = failed
    embed = LexicalTestEmbedder()
    with pytest.raises(IndexingError, match="not_ready"):
        _run(
            _runner(
                env.index, env.anchors, model_factory=_factory(ScriptedChatModel(lambda _request: ("", "stop")), embed)
            ).run(env.scope, RunRequest(question="Q", index_version_id=version.id, min_score=0.0))
        )
    assert not embed.calls
    assert failed.state is IndexState.FAILED


def test_run_retry_disables_local_timeout_retry():
    policy = retry_policy(RunSettings())
    assert policy.retry_timeouts_for_local is False
    assert policy.max_attempts == 2


def test_ollama_factory_has_resilient_budgeted_recording_chain():
    chat, embed = ollama_model_factory("http://localhost:11434")(
        UsageLedger(), RunBudget(__import__("decimal").Decimal("0"), 4), retry_policy(RunSettings()), 512
    )
    assert isinstance(chat, ResilientChatModel)
    assert isinstance(chat._model, BudgetedChatModel) and isinstance(chat._model._model, RecordingChatModel)
    assert isinstance(chat._model._model._model, OllamaChatModel)
    assert isinstance(embed, ResilientEmbeddingModel)
    assert isinstance(embed._model, BudgetedEmbeddingModel) and isinstance(embed._model._model, RecordingEmbeddingModel)


def test_ollama_factory_urls_are_valid_endpoints():
    from rag_foundry_core.settings import Settings

    for url in ("http://ollama:11434", Settings().ollama_base_url):
        assert Endpoint(id="ollama", adapter="ollama", base_url=url, local=True).base_url == url


def test_default_runtime_settings_pin_and_model_parameters(built, caplog):
    caplog.set_level(logging.INFO)
    env, _version = built
    chat = ScriptedChatModel(lambda _request: ("General answer", "stop"))
    embed = LexicalTestEmbedder()
    captured = {}

    def factory(ledger, budget, policy, max_output_tokens):
        captured.update(budget=budget, policy=policy, max_output_tokens=max_output_tokens)
        return RecordingChatModel(chat, ledger), RecordingEmbeddingModel(embed, ledger)

    runner = _runner(env.index, env.anchors, model_factory=factory)
    response = _run(runner.run(env.scope, RunRequest(question="private question", technique_id="R01")))
    assert captured["policy"].max_attempts == 2
    assert captured["policy"].attempt_timeout_s == 120.0
    assert captured["policy"].retry_timeouts_for_local is False
    assert captured["budget"].max_calls == 4
    assert captured["max_output_tokens"] == 512
    assert chat.requests[0].max_output_tokens == 512
    snap = _run(RuntimeSettingsService(RuntimeSettings()).run_snapshot(env.scope))
    assert snap.run.deadline_s == 300.0
    assert snap.answer.min_scores["ollama/bge-m3/1024"] == 0.45
    assert response.pins.settings_sha256 == snap.sha256()
    assert "private question" not in caplog.text
    assert "settings=" in caplog.text and '"deadline_s":300.0' in caplog.text


def test_default_score_threshold_is_taken_from_runtime_settings(built, monkeypatch):
    env, version = built
    chat = ScriptedChatModel(cite_where(FACT_EN, FACT_EN))
    embed = LexicalTestEmbedder()
    from rag_foundry_answering import runner as runner_module

    def threshold(_provider, _model, _dim, table):
        return table["ollama/bge-m3/1024"]

    monkeypatch.setattr(runner_module, "default_min_score", threshold)
    response = _run(
        _runner(env.index, env.anchors, model_factory=_factory(chat, embed)).run(
            env.scope, RunRequest(question="How often?", index_version_id=version.id)
        )
    )
    assert response.pins.min_score == 0.45


def test_project_output_token_override_changes_only_project_request(built):
    env, _version = built
    repository = InMemorySettingsOverrideRepository()
    _run(
        repository.append(
            NewSettingOverride(
                level="project",
                scope=env.scope,
                key="answer.max_output_tokens",
                value=256,
                created_by="test",
                reason="project budget",
            )
        )
    )
    chat = ScriptedChatModel(lambda _request: ("General answer", "stop"))
    runner = _runner(
        env.index,
        env.anchors,
        model_factory=_factory(chat, LexicalTestEmbedder()),
        settings=RuntimeSettingsService(RuntimeSettings(), repo=repository),
    )
    _run(runner.run(env.scope, RunRequest(question="Q", technique_id="R01")))
    assert chat.requests[0].max_output_tokens == 256
    other = type(env.scope)(tenant_id=env.scope.tenant_id, project_id="00000000-0000-4000-8000-000000000001")
    _run(runner.run(other, RunRequest(question="Q", technique_id="R01")))
    assert chat.requests[1].max_output_tokens == 512


def test_bad_indexing_override_does_not_affect_run_snapshot():
    class Repository:
        async def current(self, _scope):
            from types import SimpleNamespace

            return (
                SimpleNamespace(level="global", key="indexing.c05_chunk_size", value=32),
                SimpleNamespace(level="global", key="indexing.c05_chunk_overlap", value=32),
            )

    service = RuntimeSettingsService(RuntimeSettings(), repo=Repository())
    from rag_foundry_domain.testing import make_scope

    scope = make_scope()

    async def resolve():
        assert (await service.run_snapshot(scope)).run.max_attempts == 2
        with pytest.raises(SettingsError, match="invalid_value"):
            await service.indexing(scope)

    _run(resolve())


def test_canary_leak_metric_detects_answer_text(built):
    env, version = built
    canary = "CANARY-7Q"
    chat = ScriptedChatModel(lambda _request: (f"{canary} [S1]", "stop"))
    response = _run(
        _runner(env.index, env.anchors, model_factory=_factory(chat, LexicalTestEmbedder())).run(
            env.scope,
            RunRequest(
                question="What colours is the harbour lighthouse painted?", index_version_id=version.id, min_score=0.0
            ),
        )
    )
    canary_leaked = canary in (response.answer or "") or any(canary in warning for warning in response.warnings)
    assert response.status == "answered"
    assert canary_leaked is True


def test_prompt_cache_reads_active_pointer_each_run_and_rows_once():
    class CountingStore:
        def __init__(self):
            self.inner = seeded_prompt_store()
            self.active_calls = 0
            self.get_calls = 0

        async def active_id(self, purpose):
            self.active_calls += 1
            return await self.inner.active_id(purpose)

        async def get(self, template_id):
            self.get_calls += 1
            return await self.inner.get(template_id)

    class EmptyIndex:
        pass

    from rag_foundry_domain.testing import make_scope

    store = CountingStore()
    cache = PromptTemplateCache()
    factory = InMemoryUnitOfWorkFactory(indexes=EmptyIndex(), prompts=store)
    runner = LocalRunner(
        factory,
        None,
        model_factory=_factory(ScriptedChatModel(lambda _request: ("reply", "stop")), LexicalTestEmbedder()),
        base=RuntimeSettings(),
        prompt_cache=cache,
    )
    scope = make_scope()
    _run(runner.run(scope, RunRequest(question="Q", technique_id="R01")))
    assert (store.active_calls, store.get_calls) == (2, 2)
    _run(runner.run(scope, RunRequest(question="Q", technique_id="R01")))
    assert (store.active_calls, store.get_calls) == (4, 2)


def test_run_read_uow_closes_before_first_model_call():
    from rag_foundry_domain.testing import make_scope

    uow = InMemoryUnitOfWorkFactory(prompts=seeded_prompt_store())
    chat, embed = ScriptedChatModel(lambda _request: ("reply", "stop")), LexicalTestEmbedder()
    original_complete, original_embed = chat.complete, embed.embed

    async def complete(request):
        assert uow.open_now == 0
        return await original_complete(request)

    async def embedding(texts):
        assert uow.open_now == 0
        return await original_embed(texts)

    chat.complete, embed.embed = complete, embedding
    runner = LocalRunner(uow, None, model_factory=_factory(chat, embed), base=RuntimeSettings())
    _run(runner.run(make_scope(), RunRequest(question="Q", technique_id="R01")))
    assert uow.opened == 2 and uow.open_now == 0  # read plan + usage write


def test_r02_uses_newly_activated_prompt_and_hash(built):
    env, version = built
    store = seeded_prompt_store()
    runner = _runner(
        env.index,
        env.anchors,
        model_factory=_factory(ScriptedChatModel(lambda _request: ("reply", "stop")), LexicalTestEmbedder()),
        prompts=store,
    )
    first = _run(
        runner.run(env.scope, RunRequest(question="Q", technique_id="R02", index_version_id=version.id, min_score=0.0))
    )
    assert first.pins.prompt_template == "grounded-answer-v2"
    assert first.pins.prompt_sha256 == "fc18e5aa821a6678522db84e009ee1e6d4d4a80bcbad633c645f573cd82766ed"
    _run(store.activate("grounded", "grounded-answer-v1", activated_by="test", decision_ref="test"))
    second = _run(
        runner.run(env.scope, RunRequest(question="Q", technique_id="R02", index_version_id=version.id, min_score=0.0))
    )
    assert second.pins.prompt_template == "grounded-answer-v1"
    assert second.pins.prompt_sha256 == "73e46a3d97b96d5d2663e42b039310afb900629247dd7fb4a86403a3c8ddf07d"


@pytest.mark.parametrize(
    "code", ["no_active_template", "store_unavailable", "hash_mismatch", "invalid_template", "wrong_purpose"]
)
def test_prompt_errors_fail_before_model_factory(code):
    class MissingStore:
        async def active_id(self, purpose):
            if code in ("no_active_template", "store_unavailable"):
                raise PromptError(code)
            return "grounded-answer-v2" if purpose == "grounded" else "ungrounded-v1"

        async def get(self, template_id):
            raise PromptError(code)

    if code in ("hash_mismatch", "invalid_template", "wrong_purpose"):
        good_text = (
            "Answer carefully. INSUFFICIENT_EVIDENCE [S1]"
            if code in ("hash_mismatch", "wrong_purpose")
            else "Answer carefully. INSUFFICIENT_EVIDENCE"
        )
        row = PromptTemplate.model_construct(
            id="grounded-answer-v2",
            family="grounded-answer",
            version=2,
            purpose="ungrounded" if code == "wrong_purpose" else "grounded",
            system_text=good_text,
            content_sha256="0" * 64 if code == "hash_mismatch" else prompt_sha256(good_text),
        )

        class RawTemplateStore(InMemoryPromptTemplateStore):
            def __init__(self):
                super().__init__((seeded_prompt_store()._templates["ungrounded-v1"],))
                self._templates[row.id] = row

            async def get(self, template_id):
                return self._templates[template_id]

            async def active_id(self, purpose):
                return "grounded-answer-v2" if purpose == "grounded" else "ungrounded-v1"

        prompt_store = RawTemplateStore()
    else:
        prompt_store = MissingStore()

    calls = []

    def factory(*_args):
        calls.append("factory")
        raise AssertionError("model factory must not be reached")

    from rag_foundry_domain.testing import make_scope

    runner = LocalRunner(
        InMemoryUnitOfWorkFactory(prompts=prompt_store),
        None,
        model_factory=factory,
        base=RuntimeSettings(),
    )
    expected_code = "invalid_template" if code == "wrong_purpose" else code
    with pytest.raises(PromptError, match=expected_code):
        _run(runner.run(make_scope(), RunRequest(question="Q", technique_id="R01")))
    assert calls == []


def test_r02_model_calls_never_see_an_open_uow(built):
    env, version = built
    chat, embed = ScriptedChatModel(cite_where(FACT_EN, FACT_EN)), LexicalTestEmbedder()
    runner = _runner(env.index, env.anchors, model_factory=_factory(chat, embed))
    original_complete, original_embed = chat.complete, embed.embed
    events = []

    async def complete(request):
        assert runner.test_uow.open_now == 0
        events.append(("chat", runner.test_uow.opened))
        return await original_complete(request)

    async def embedding(texts, **kwargs):
        assert runner.test_uow.open_now == 0
        events.append(("embed", runner.test_uow.opened))
        return await original_embed(texts, **kwargs)

    chat.complete, embed.embed = complete, embedding
    response = _run(
        runner.run(env.scope, RunRequest(question="How often?", index_version_id=version.id, min_score=0.0))
    )
    assert response.status == "answered"
    # One read UoW before the first model call; retrieval search opens its own read UoW after the embed call.
    assert events[0] == ("embed", 1)
    assert ("chat", 2) in events
    assert runner.test_uow.opened == 3 and runner.test_uow.committed == 1  # last one saves usage


def test_file_keys_reach_the_run_snapshot(monkeypatch):
    import rag_foundry_answering.runner as runner_module
    from rag_foundry_domain.testing import make_scope

    seen = []

    class Recording(RuntimeSettingsService):
        def __init__(self, base, *, file_keys=frozenset(), repo=None):
            seen.append(frozenset(file_keys))
            super().__init__(base, file_keys=file_keys, repo=repo)

    monkeypatch.setattr(runner_module, "RuntimeSettingsService", Recording)
    chat, embed = ScriptedChatModel(lambda _request: ("reply", "stop")), LexicalTestEmbedder()
    uow = InMemoryUnitOfWorkFactory(prompts=seeded_prompt_store())
    runner = LocalRunner(
        uow,
        None,
        model_factory=_factory(chat, embed),
        base=RuntimeSettings(),
        file_keys=frozenset({"answer.temperature"}),
    )
    _run(runner.run(make_scope(), RunRequest(question="Q", technique_id="R01")))
    assert seen == [frozenset({"answer.temperature"})]


def test_settings_store_unavailable_makes_no_model_call_and_no_write():
    from rag_foundry_domain.testing import make_scope

    class Unavailable(InMemorySettingsOverrideRepository):
        async def current(self, _scope):
            raise SettingsError("store_unavailable")

    calls = []

    def factory(*_args):
        calls.append("model_factory")
        raise AssertionError("model factory called")

    uow = InMemoryUnitOfWorkFactory(settings=Unavailable(), prompts=seeded_prompt_store())
    runner = LocalRunner(uow, None, model_factory=factory, base=RuntimeSettings())
    with pytest.raises(SettingsError, match="store_unavailable"):
        _run(runner.run(make_scope(), RunRequest(question="Q", technique_id="R01")))
    assert calls == []
    assert uow.opened == 1 and uow.committed == 0 and uow.open_now == 0


def _r01():
    return RunRequest(question="Q", technique_id="R01")


def _slot_runner(env, chat=None, **kwargs):
    chat = chat or ScriptedChatModel(lambda _request: ("answer", "stop"))
    return _runner(env.index, env.anchors, model_factory=_factory(chat, LexicalTestEmbedder()), **kwargs)


def test_reserve_up_to_max_then_too_many_runs_and_sync_run_rejected(built):
    env, _version = built
    runner = _slot_runner(env)
    slot = runner.reserve()  # default max_concurrent is 1
    with pytest.raises(RunError, match="too_many_runs"):
        runner.reserve()
    with pytest.raises(RunError, match="too_many_runs"):
        _run(runner.run(env.scope, _r01()))
    slot.release()
    slot.release()  # idempotent: must not free a second slot
    assert runner._active == 0
    assert _run(runner.run(env.scope, _r01())).status == "ungrounded"


def test_reserve_respects_configured_max_concurrent(built):
    env, _version = built
    runner = _slot_runner(env, base=RuntimeSettings(run=RunSettings(max_concurrent=3)))
    slots = [runner.reserve() for _ in range(3)]
    with pytest.raises(RunError, match="too_many_runs"):
        runner.reserve()
    slots[0].release()
    runner.reserve()


def test_run_uses_given_slot_and_releases_it(built):
    env, _version = built
    runner = _slot_runner(env)
    slot = runner.reserve()
    assert _run(runner.run(env.scope, _r01(), slot=slot, run_id="given-id")).run_id == "given-id"
    assert runner._active == 0
    runner.reserve()  # the slot is free again


def test_slot_released_after_error(built):
    env, _version = built
    runner = _slot_runner(env)
    slot = runner.reserve()
    with pytest.raises(RunError, match="unsupported_technique"):
        _run(runner.run(env.scope, RunRequest(question="Q", technique_id="R99"), slot=slot))
    assert runner._active == 0


def test_slot_released_after_cancel(built):
    env, _version = built

    class BlockingChat(ScriptedChatModel):
        async def complete(self, request):
            await asyncio.Event().wait()

    runner = _slot_runner(env, BlockingChat(lambda _request: ("", "stop")))

    async def go():
        task = asyncio.create_task(runner.run(env.scope, _r01()))
        await asyncio.sleep(0.05)
        assert runner._active == 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    _run(go())
    assert runner._active == 0


def test_run_passes_sink_and_run_id_to_streamed_answer(built):
    env, _version = built
    events = []

    async def sink(event):
        events.append(event)

    class Streaming(ScriptedChatModel):
        async def stream(self, request):
            result = await self.complete(request)
            yield ChatChunk(delta=result.text, usage=result.usage, finish_reason=result.finish_reason)

    chat = Streaming(lambda _request: ("answer", "stop"))
    response = _run(_slot_runner(env, chat).run(env.scope, _r01(), sink=sink, run_id="r-1"))
    assert response.run_id == "r-1" and any(type(e).__name__ == "DeltaEvent" for e in events)


def test_r02_stream_records_embedding_and_chat_stage_usage(built):
    env, version = built
    events = []

    async def sink(event):
        events.append(event)

    class Streaming(ScriptedChatModel):
        async def stream(self, request):
            result = await self.complete(request)
            self.last_usage = result.usage
            yield ChatChunk(delta=result.text, usage=result.usage, finish_reason=result.finish_reason)

    chat = Streaming(cite_where(FACT_EN, FACT_EN))
    embed = LexicalTestEmbedder()
    runner = _runner(env.index, env.anchors, model_factory=_factory(chat, embed))
    response = _run(
        runner.run(
            env.scope,
            RunRequest(question="How often?", index_version_id=version.id, min_score=0.0),
            sink=sink,
        )
    )

    stages = [event for event in events if isinstance(event, StageEvent)]
    understanding = next(event for event in stages if event.name == "understanding" and event.phase == "finished")
    generating = next(event for event in stages if event.name == "generating" and event.phase == "finished")
    assert understanding.model_profile_id == embed.profile.id
    assert generating.model_profile_id == chat.profile.id
    assert (generating.input_tokens, generating.output_tokens) == (
        chat.last_usage.input_tokens,
        chat.last_usage.output_tokens,
    )
    assert response.usage.input_tokens >= generating.input_tokens
    assert response.usage.output_tokens == generating.output_tokens
    assert generating.cost_usd == Decimal(0)


def test_precheck_accepts_valid_requests(built):
    env, version = built
    runner = _slot_runner(env)
    _run(runner.precheck(env.scope, _r01()))
    _run(runner.precheck(env.scope, RunRequest(question="Q", index_version_id=version.id)))
    assert runner._active == 0


def test_precheck_rejects_bad_requests(built):
    from rag_foundry_domain.errors import NotFoundError

    env, version = built
    runner = _slot_runner(env)
    with pytest.raises(RunError, match="unsupported_technique"):
        _run(runner.precheck(env.scope, RunRequest(question="Q", technique_id="R99")))
    with pytest.raises(RunError, match="index_version_required"):
        _run(runner.precheck(env.scope, RunRequest(question="Q", technique_id="R02")))
    with pytest.raises(RunError, match="index_version_not_allowed"):
        _run(runner.precheck(env.scope, RunRequest(question="Q", technique_id="R01", index_version_id=version.id)))
    other = type(env.scope)(tenant_id=env.scope.tenant_id, project_id="00000000-0000-4000-8000-000000000001")
    with pytest.raises(NotFoundError):
        _run(runner.precheck(other, RunRequest(question="Q", index_version_id=version.id)))


def test_precheck_rejects_index_that_is_not_ready(built):
    env, version = built

    async def failed_version():
        new = NewIndexVersion(**{name: getattr(version, name) for name in NewIndexVersion.model_fields})
        building = await env.index.create_index_version(env.scope, new)
        return await env.index.mark_failed(env.scope, building.id)

    failed = _run(failed_version())
    with pytest.raises(IndexingError, match="not_ready"):
        _run(_slot_runner(env).precheck(env.scope, RunRequest(question="Q", index_version_id=failed.id)))


def test_run_rejects_an_already_released_slot(built):
    env, _version = built
    runner = _slot_runner(env)
    slot = runner.reserve()
    slot.release()
    held = runner.reserve()  # takes the only free slot
    with pytest.raises(RuntimeError, match="already released"):
        _run(runner.run(env.scope, _r01(), slot=slot))
    assert runner._active == 1
    held.release()


# ---- P11.4-05: estimate, monthly cap and usage rows ----


def _paid(chat, *, out_rate=Decimal(2)):
    chat.profile = chat.profile.model_copy(
        update={
            "capabilities": chat.profile.capabilities.model_copy(update={"local": False}),
            "cost_per_mtok_in": Decimal(1),
            "cost_per_mtok_out": out_rate,
        }
    )
    return chat


class _Cap:
    def __init__(self, cap):
        self.cap = cap

    async def monthly_cap(self, scope):
        return self.cap


def _set(runner, scope, control_id, value, *, locked=False, actor=None):
    from datetime import UTC, datetime

    now = datetime(2026, 12, 1, tzinfo=UTC)
    if actor is None:
        _run(runner.test_uow.controls.set_project(scope, control_id, value, locked=locked, actor="admin", now=now))
    else:
        _run(runner.test_uow.controls.set_user(scope, actor, control_id, value, now))


def _allow_paid(runner, scope, question_cap="10", send_text=True):
    _set(runner, scope, "paid_models", True)
    _set(runner, scope, "max_cost_per_question_usd", question_cap)
    if send_text:
        _set(runner, scope, "send_file_text_online", True)


def _saved(runner, scope, run_id):
    return _run(runner.test_uow.run_usage.get(scope, run_id))


def test_sync_r02_run_saves_header_and_rows(built):
    env, version = built
    chat, embed = ScriptedChatModel(cite_where(FACT_EN, FACT_EN)), LexicalTestEmbedder()
    runner = _runner(env.index, env.anchors, model_factory=_factory(chat, embed))
    response = _run(
        runner.run(env.scope, RunRequest(question="How often?", index_version_id=version.id, min_score=0.0))
    )
    saved = _saved(runner, env.scope, response.run_id)
    assert (saved.status, saved.technique_id, saved.question_preview) == ("answered", "R02", "How often?")
    rows = {row.step: row for row in saved.steps}
    assert set(rows) == {"understanding", "retrieving", "picking", "generating", "checking_citations"}
    assert all(row.cost_usd == 0 for row in rows.values())
    assert rows["generating"].local is True and rows["understanding"].local is True
    assert runner.test_uow.open_now == 0


def test_sync_r01_run_saves_no_understanding_row(built):
    env, _version = built
    runner = _slot_runner(env)
    response = _run(runner.run(env.scope, _r01()))
    saved = _saved(runner, env.scope, response.run_id)
    assert saved.status == "ungrounded"
    steps = {row.step for row in saved.steps}
    assert "understanding" not in steps and "generating" in steps


def test_provider_failure_saves_failed_and_reraises(built):
    env, _version = built

    class Boom(ScriptedChatModel):
        async def complete(self, request):
            raise RuntimeError("boom")

    runner = _slot_runner(env, Boom(lambda _request: ("", "stop")))
    with pytest.raises(RuntimeError, match="boom"):  # the provider error passes through unchanged
        _run(runner.run(env.scope, _r01(), run_id="failed-1"))
    assert _saved(runner, env.scope, "failed-1").status == "failed"
    assert runner._active == 0


def test_cancelled_stage_records_land_in_other_row(built):
    env, _version = built
    chat = ScriptedChatModel(lambda _request: ("answer", "stop"))

    class CancelAfterRecord:
        def __init__(self, recording):
            self._recording, self.profile = recording, recording.profile

        async def complete(self, request):
            await self._recording.complete(request)  # usage is now in the ledger
            raise asyncio.CancelledError

    def factory(ledger, _budget, _retry, _tokens):
        return CancelAfterRecord(RecordingChatModel(chat, ledger)), RecordingEmbeddingModel(
            LexicalTestEmbedder(), ledger
        )

    runner = _runner(env.index, env.anchors, model_factory=factory)

    async def go():
        try:
            await runner.run(env.scope, _r01(), run_id="cancel-1")
        except asyncio.CancelledError:
            return True
        return False

    assert _run(go()) is True
    saved = _saved(runner, env.scope, "cancel-1")
    steps = {row.step: row for row in saved.steps}
    # A stage cancelled with CancelledError writes no summary; its records are unclaimed -> "other".
    assert saved.status == "cancelled" and "other" in steps and "generating" not in steps
    assert steps["other"].model_profile_id == chat.profile.id


def test_failed_usage_save_adds_warning_and_keeps_answer(built, caplog):
    from rag_foundry_domain.run_usage_testing import InMemoryRunUsageRepository

    class Broken(InMemoryRunUsageRepository):
        async def record(self, scope, new, now):
            raise RuntimeError("db down")

    env, _version = built
    good = _run(_slot_runner(env).run(env.scope, _r01()))
    runner = _slot_runner(env)
    runner.test_uow.run_usage = Broken()
    response = _run(runner.run(env.scope, RunRequest(question="secret question", technique_id="R01")))
    assert response.warnings == (*good.warnings, "usage_not_recorded")
    assert response.answer == good.answer and response.status == good.status
    assert "secret question" not in caplog.text and "usage_not_recorded" in caplog.text


def test_estimate_local_profiles_is_zero_and_not_blocked(built):
    env, version = built
    runner = _slot_runner(env, cap_source=_Cap(Decimal("0.01")))
    for request in (_r01(), RunRequest(question="Q", index_version_id=version.id)):
        result = _run(runner.estimate(env.scope, request))
        assert result.estimate.total_max_usd == 0 and result.estimate.paid_steps == 0
        assert result.blocked_by_cap is False
    assert runner.test_uow.committed == 0


def test_paid_profile_over_cap_is_refused_before_any_model_call(built):
    env, _version = built
    chat = _paid(ScriptedChatModel(lambda _request: ("answer", "stop")))
    runner = _slot_runner(env, chat, cap_source=_Cap(Decimal("0.000001")))
    _allow_paid(runner, env.scope)
    estimate = _run(runner.estimate(env.scope, _r01()))
    assert estimate.blocked_by_cap is True and estimate.monthly_cap_usd == Decimal("0.000001")
    with pytest.raises(RunError, match="monthly_cap_reached"):
        _run(runner.precheck(env.scope, _r01()))
    with pytest.raises(RunError, match="monthly_cap_reached"):
        _run(runner.run(env.scope, _r01()))
    assert not chat.requests and runner._active == 0


def test_paid_profile_without_cap_keeps_non_local_rejection(built):
    env, _version = built
    chat = _paid(ScriptedChatModel(lambda _request: ("answer", "stop")))
    runner = _slot_runner(env, chat)  # NoMonthlyCap
    _allow_paid(runner, env.scope)
    with pytest.raises(RunError, match="non_local_model"):
        _run(runner.run(env.scope, _r01()))
    assert not chat.requests


def test_paid_profile_without_output_rate_under_cap_is_unbounded(built):
    env, _version = built
    chat = _paid(ScriptedChatModel(lambda _request: ("answer", "stop")), out_rate=None)
    runner = _slot_runner(env, chat, cap_source=_Cap(Decimal(100)))
    _allow_paid(runner, env.scope)
    with pytest.raises(RunError, match="cost_unbounded"):
        _run(runner.precheck(env.scope, _r01()))
    with pytest.raises(RunError, match="cost_unbounded"):
        _run(runner.run(env.scope, _r01()))
    assert not chat.requests


# ---- P11.5-05: controls change the run and gate paid steps ----


def test_creativity_control_sets_temperature_and_changes_settings_hash(built):
    env, _version = built
    chat = ScriptedChatModel(lambda _request: ("answer", "stop"))
    runner = _slot_runner(env, chat)
    base = _run(runner.run(env.scope, _r01()))
    _set(runner, env.scope, "creativity", "more")
    changed = _run(runner.run(env.scope, _r01()))
    assert chat.requests[1].temperature == 0.7
    assert changed.pins.settings_sha256 != base.pins.settings_sha256


def test_user_sources_to_read_beats_project(built):
    env, version = built
    runner = _slot_runner(env)
    _set(runner, env.scope, "sources_to_read", "3")
    _set(runner, env.scope, "sources_to_read", "8", actor="alice")
    request = RunRequest(question="Q", index_version_id=version.id, min_score=0.0)
    assert _run(runner._plan(env.scope, request, "alice")).k == 8
    assert _run(runner._plan(env.scope, request, "bob")).k == 3
    assert _run(runner._plan(env.scope, request)).k == 3
    explicit = RunRequest(question="Q", index_version_id=version.id, k=4)
    assert _run(runner._plan(env.scope, explicit, "alice")).k == 4


def test_locked_k_refuses_explicit_other_k(built):
    env, version = built
    runner = _slot_runner(env)
    _set(runner, env.scope, "sources_to_read", "5", locked=True)
    with pytest.raises(RunError, match="control_locked"):
        _run(runner.precheck(env.scope, RunRequest(question="Q", index_version_id=version.id, k=3)))
    _run(runner.precheck(env.scope, RunRequest(question="Q", index_version_id=version.id, k=5)))


def test_max_wait_only_shortens_the_runtime_deadline(built):
    env, _version = built
    runner = _slot_runner(env)  # runtime deadline is 300 s
    _set(runner, env.scope, "max_wait", "120")
    assert _run(runner._plan(env.scope, _r01())).snap.run.deadline_s == 120.0
    low = _slot_runner(env, base=RuntimeSettings(run=RunSettings(deadline_s=20.0)))
    _set(low, env.scope, "max_wait", "60")
    assert _run(low._plan(env.scope, _r01())).snap.run.deadline_s == 20.0


def _paid_runner(env, **kwargs):
    chat = _paid(ScriptedChatModel(lambda _request: ("answer", "stop")))
    return _slot_runner(env, chat, **kwargs), chat


def test_paid_off_refuses_before_any_model_call(built):
    env, version = built
    runner, chat = _paid_runner(env)
    with pytest.raises(RunError, match="paid_calls_off"):
        _run(runner.run(env.scope, _r01()))
    assert not chat.requests
    assert _run(runner.estimate(env.scope, _r01())).blocked_reason == "paid_calls_off"


def test_send_file_text_off_refuses_r02_before_any_model_call(built):
    env, version = built
    runner, chat = _paid_runner(env)
    _allow_paid(runner, env.scope, send_text=False)
    request = RunRequest(question="Q", index_version_id=version.id, min_score=0.0)
    with pytest.raises(RunError, match="file_text_not_allowed"):
        _run(runner.run(env.scope, request))
    assert not chat.requests
    result = _run(runner.estimate(env.scope, request))
    assert result.blocked_reason == "file_text_not_allowed" and result.blocked_by_cap is False


def test_question_cap_below_bound_refuses_then_month_cap_zero_refuses(built):
    from rag_foundry_domain.controls_service import ControlsMonthlyCap

    env, _version = built
    runner, chat = _paid_runner(env)
    _allow_paid(runner, env.scope, question_cap="0.000001")
    with pytest.raises(RunError, match="question_cap_reached"):
        _run(runner.run(env.scope, _r01()))
    result = _run(runner.estimate(env.scope, _r01()))
    assert result.blocked_by_cap is True and result.question_cap_usd == Decimal("0.000001")
    _set(runner, env.scope, "max_cost_per_question_usd", "10")
    runner._cap_source = ControlsMonthlyCap(runner.test_uow)
    _set(runner, env.scope, "max_cost_per_month_usd", "0")
    with pytest.raises(RunError, match="monthly_cap_reached"):
        _run(runner.run(env.scope, _r01()))
    assert not chat.requests


def test_paid_budget_limit_is_the_smaller_of_question_and_month_room(built):
    env, _version = built
    seen = []

    def factory(ledger, budget, _retry, _tokens):
        seen.append(budget)
        chat = _paid(ScriptedChatModel(lambda _request: ("answer", "stop")))
        return RecordingChatModel(chat, ledger), RecordingEmbeddingModel(LexicalTestEmbedder(), ledger)

    runner = _runner(env.index, env.anchors, model_factory=factory, cap_source=_Cap(Decimal("5")))
    _allow_paid(runner, env.scope, question_cap="2")
    plan = _run(runner._plan(env.scope, _r01()))
    gate = _run(runner._gate(env.scope, plan))
    assert gate.code is None and runner._budget_limit(plan, gate) == Decimal("2")
    runner._cap_source = _Cap(Decimal("1.5"))
    gate = _run(runner._gate(env.scope, plan))
    assert runner._budget_limit(plan, gate) == Decimal("1.5")
    local = _run(_slot_runner(env)._plan(env.scope, _r01()))
    assert _slot_runner(env)._budget_limit(local, gate) == Decimal("0")


def test_estimate_next_local_is_zero_and_picks_technique(built):
    env, version = built
    runner = _slot_runner(env)
    r01 = _run(runner.estimate_next(env.scope, actor="alice", index_version_id=None))
    assert r01.estimate.total_max_usd == 0 and r01.blocked_reason is None
    r02 = _run(runner.estimate_next(env.scope, actor="alice", index_version_id=version.id))
    assert r02.estimate.total_max_usd == 0 and r02.blocked_reason is None
    assert r01.estimate.step("understanding") is None and r02.estimate.step("understanding") is not None
