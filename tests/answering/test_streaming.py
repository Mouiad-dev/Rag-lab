import asyncio

import pytest
import test_answer_service
from _fixture import FACT_EN, QUERY_EN
from _scripted_chat import ScriptedChatModel, cite_where
from _templates import prompt_templates
from rag_foundry_answering.citations import normalize_nonce_markers
from rag_foundry_answering.events import DeltaEvent, EvidenceEvent, MarkerStreamFilter, StageEvent
from rag_foundry_answering.service import AnswerConfig, AnswerService, RunPrompts
from rag_foundry_domain.errors import RunError
from rag_foundry_domain.runtime_settings import ANSWER_MAX_EVIDENCE_CHARS_MAX
from rag_foundry_indexing import DenseConfig, DenseRetriever, NoRetrieval, NoRetrievalConfig
from rag_foundry_providers.fake import FakeChatModel, fake_chat_profile
from rag_foundry_providers.ledger import RecordingChatModel, RecordingEmbeddingModel, UsageLedger
from rag_foundry_providers.messages import ChatChunk
from rag_foundry_techniques.kinds import RetrievalResult

built = test_answer_service.built  # reuse the fixture

NONCE = "0123456789abcdef"
CONFIG = AnswerConfig(min_score=-1.0, max_evidence_chars=ANSWER_MAX_EVIDENCE_CHARS_MAX)
PROMPTS = RunPrompts(*prompt_templates())
ARABIC = "الجواب هنا"


class StreamingScripted(ScriptedChatModel):
    """Scripted chat that streams its text in `size`-character pieces; `final=False` omits the final chunk."""

    def __init__(self, responder, *, size=3, final=True, profile=None):
        super().__init__(responder, profile)
        self.size, self.final = size, final

    async def stream(self, request):
        self.requests.append(request)
        text, finish_reason = self.responder(request)
        usage = (await FakeChatModel(self.profile).complete(request)).usage
        pieces = [text[i : i + self.size] for i in range(0, len(text), self.size)] or [""]
        for piece in pieces[:-1]:
            yield ChatChunk(delta=piece)
        if self.final:
            yield ChatChunk(delta=pieces[-1], usage=usage, finish_reason=finish_reason)
        else:
            yield ChatChunk(delta=pieces[-1])


class StaticRetriever:
    def __init__(self, result):
        self.result = result

    async def retrieve(self, query):
        return self.result


async def _call(
    built, responder, *, stream, grounded=True, retriever=None, profile=None, size=3, final=True, sink=None
):
    scope, index, anchors, embedder, version = built
    ledger = UsageLedger()
    if retriever is None and grounded:
        dense = DenseRetriever(
            DenseConfig(k=5),
            scope=scope,
            index_version=version,
            index=index,
            embedder=RecordingEmbeddingModel(embedder, UsageLedger()),
        )
        retriever = StaticRetriever(await dense.retrieve(QUERY_EN))
    elif retriever is None:
        retriever = NoRetrieval(NoRetrievalConfig())
    chat = StreamingScripted(responder, size=size, final=final, profile=profile)
    events = []

    async def collect(event):
        events.append(event)

    service = AnswerService(anchors, nonce_factory=lambda: NONCE, run_id_factory=lambda: "factory-id")
    response = await service.answer(
        scope,
        QUERY_EN,
        prompts=PROMPTS,
        retriever=retriever,
        technique_version="1.0.0",
        index_version=version if grounded else None,
        chat=RecordingChatModel(chat, ledger),
        ledger=ledger,
        config=CONFIG if grounded else AnswerConfig(),
        sink=(sink or collect) if stream else None,
        run_id="fixed-run",
    )
    return response, events


def _both(built, responder, **kwargs):
    streamed, events = asyncio.run(_call(built, responder, stream=True, **kwargs))
    plain, _ = asyncio.run(_call(built, responder, stream=False, **kwargs))
    return streamed, plain, events


CASES = {
    "answered": (lambda: cite_where(FACT_EN, FACT_EN), "answered", None, True),
    "uncited": (lambda: lambda _r: ("A plain claim without markers.", "stop"), "abstained", "uncited_answer", True),
    "invalid": (lambda: lambda _r: ("A claim [S9].", "stop"), "abstained", "invalid_citation", True),
    "truncated": (lambda: lambda _r: (f"{FACT_EN} [S1]", "length"), "abstained", "truncated_output", True),
    "ungrounded": (lambda: lambda _r: ("General answer here.", "stop"), "ungrounded", None, False),
}


@pytest.mark.parametrize("name", list(CASES))
def test_stream_equals_non_stream(built, name):
    make, status, reason, grounded = CASES[name]
    streamed, plain, events = _both(built, make(), grounded=grounded)
    assert streamed == plain and streamed.run_id == "fixed-run"
    assert streamed.status == status and streamed.abstention_reason == reason
    assert streamed.usage == plain.usage and streamed.usage.model_calls == 1
    assert any(isinstance(e, DeltaEvent) for e in events)


@pytest.mark.parametrize("prefix", ["Answer ", ARABIC + " "])
def test_filter_every_split_position_never_leaks_nonce(prefix):
    full = f"{prefix}[S1 {NONCE}] and [S12 {NONCE}], [S2] [S3 {NONCE[:5]} x] [ [S {NONCE[:3]}"
    expected = normalize_nonce_markers(full, NONCE)
    for i in range(len(full) + 1):
        f = MarkerStreamFilter(NONCE)
        pieces = [f.feed(full[:i]), f.feed(full[i:]), f.flush()]
        assert all(NONCE not in p for p in pieces)
        assert "".join(pieces) == expected
    f = MarkerStreamFilter(NONCE)
    pieces = [f.feed(ch) for ch in full] + [f.flush()]
    assert all(NONCE not in p for p in pieces) and "".join(pieces) == expected


def test_filter_drops_stray_nonce_and_rejects_bad_nonce():
    f = MarkerStreamFilter(NONCE)
    assert NONCE not in f.feed(f"a {NONCE} b") + f.flush()
    with pytest.raises(ValueError):
        MarkerStreamFilter("nope")


@pytest.mark.parametrize("prefix", ["Fact ", ARABIC + " "])
def test_service_stream_never_leaks_nonce_at_any_chunk_size(built, prefix):
    text = f"{prefix}[S1 {NONCE}] done"
    for size in (1, 2, 5, 7):
        streamed, plain, events = _both(built, lambda _r: (text, "stop"), size=size)
        deltas = [e.text for e in events if isinstance(e, DeltaEvent)]
        assert deltas and all(NONCE not in d for d in deltas)
        assert "".join(deltas) == normalize_nonce_markers(text, NONCE)
        assert streamed == plain and streamed.status == "answered"


def test_event_order(built):
    _streamed, _plain, events = _both(built, cite_where(FACT_EN, FACT_EN))
    kinds = [(e.name, e.phase) if isinstance(e, StageEvent) else type(e).__name__ for e in events]
    assert kinds[:6] == [
        ("retrieving", "started"),
        ("retrieving", "finished"),
        ("picking", "started"),
        ("picking", "finished"),
        "EvidenceEvent",
        ("generating", "started"),
    ]
    assert kinds[-3:] == [
        ("generating", "finished"),
        ("checking_citations", "started"),
        ("checking_citations", "finished"),
    ]
    assert set(kinds[6:-3]) == {"DeltaEvent"}
    assert all(e.text for e in events if isinstance(e, DeltaEvent))
    evidence = next(e for e in events if isinstance(e, EvidenceEvent))
    assert evidence.evidence and evidence.evidence[0].marker == "S1"


def test_chat_error_inside_generating_emits_failed_stage_then_propagates(built):
    def boom(_request):
        raise ConnectionError("provider down")

    events = []

    async def collect(event):
        events.append(event)

    with pytest.raises(ConnectionError):
        asyncio.run(_call(built, boom, stream=True, sink=collect))
    stages = [(e.name, e.phase) for e in events if isinstance(e, StageEvent)]
    assert ("generating", "started") in stages and stages[-1] == ("generating", "failed")
    assert ("generating", "finished") not in stages and ("checking_citations", "started") not in stages


def test_no_evidence_abstain_emits_no_generating(built):
    version = built[4]
    empty = StaticRetriever(
        RetrievalResult(technique_id="R02", grounding="corpus", index_version_id=version.id, hits=())
    )
    streamed, events = asyncio.run(_call(built, lambda _r: ("never", "stop"), stream=True, retriever=empty))
    assert streamed.status == "abstained" and streamed.abstention_reason == "no_evidence"
    kinds = [e.name if isinstance(e, StageEvent) else type(e).__name__ for e in events]
    assert "generating" not in kinds and "DeltaEvent" not in kinds and kinds[0] == "retrieving"


def test_missing_final_finish_reason_is_stream_incomplete(built):
    with pytest.raises(RunError, match="stream_incomplete"):
        asyncio.run(_call(built, cite_where(FACT_EN, FACT_EN), stream=True, final=False))


def test_non_streaming_profile_with_sink_emits_no_deltas(built):
    profile = fake_chat_profile(streaming=False)
    streamed, plain, events = _both(built, cite_where(FACT_EN, FACT_EN), profile=profile)
    assert streamed == plain and streamed.status == "answered"
    assert not any(isinstance(e, DeltaEvent) for e in events)
    assert [(e.name, e.phase) for e in events if isinstance(e, StageEvent)] == [
        ("retrieving", "started"),
        ("retrieving", "finished"),
        ("picking", "started"),
        ("picking", "finished"),
        ("generating", "started"),
        ("generating", "finished"),
        ("checking_citations", "started"),
        ("checking_citations", "finished"),
    ]


def test_raising_sink_propagates(built):
    async def boom(_event):
        raise ConnectionError("client gone")

    with pytest.raises(ConnectionError):
        asyncio.run(_call(built, cite_where(FACT_EN, FACT_EN), stream=True, sink=boom))


def test_run_id_factory_still_used_without_run_id(built):
    scope, _index, anchors, _embedder, _version = built

    async def go():
        service = AnswerService(anchors, nonce_factory=lambda: NONCE, run_id_factory=lambda: "factory-id")
        return await service.answer(
            scope,
            "Q",
            prompts=PROMPTS,
            retriever=NoRetrieval(NoRetrievalConfig()),
            technique_version="1.0.0",
            index_version=None,
            chat=ScriptedChatModel(lambda _r: ("General answer", "stop")),
            ledger=UsageLedger(),
            config=AnswerConfig(),
        )

    assert asyncio.run(go()).run_id == "factory-id"


@pytest.mark.parametrize("prefix", ["Answer ", ARABIC + " "])
@pytest.mark.parametrize("suffix", ["[S1 {n}", "{n}", "[S12 012345678", "x [S1 "])
def test_filter_unclosed_marker_or_bare_nonce_never_leaks(prefix, suffix):
    full = prefix + suffix.format(n=NONCE)
    for i in range(len(full) + 1):
        f = MarkerStreamFilter(NONCE)
        pieces = [f.feed(full[:i]), f.feed(full[i:]), f.flush()]
        assert all(NONCE[:8] not in p for p in pieces)
    f = MarkerStreamFilter(NONCE)
    pieces = [f.feed(ch) for ch in full] + [f.flush()]
    assert all(NONCE[:8] not in p for p in pieces)


def test_service_truncated_mid_marker_never_leaks_nonce(built):
    text = f"{ARABIC} [S1 {NONCE}"
    for size in (1, 4, 100):
        streamed, plain, events = _both(built, lambda _r: (text, "length"), size=size)
        deltas = [e.text for e in events if isinstance(e, DeltaEvent)]
        assert all(NONCE[:8] not in d for d in deltas)
        assert streamed == plain and streamed.abstention_reason == "truncated_output"


def test_stray_nonce_stream_equals_non_stream_invalid_citation(built):
    text = f"Fact [S1] stray {NONCE} tail"
    streamed, plain, events = _both(built, lambda _r: (text, "stop"))
    assert streamed == plain and streamed.abstention_reason == "invalid_citation"
    assert all(NONCE not in e.text for e in events if isinstance(e, DeltaEvent))


def test_provider_stream_is_closed_when_sink_raises(built):
    closed = []

    class Tracking(StreamingScripted):
        async def stream(self, request):
            try:
                async for chunk in super().stream(request):
                    yield chunk
            finally:
                closed.append(True)

    async def boom(_event):
        raise ConnectionError("client gone")

    scope, index, anchors, embedder, version = built

    async def go():
        dense = DenseRetriever(
            DenseConfig(k=5),
            scope=scope,
            index_version=version,
            index=index,
            embedder=RecordingEmbeddingModel(embedder, UsageLedger()),
        )

        async def only_delta(event):
            if isinstance(event, DeltaEvent):
                await boom(event)

        service = AnswerService(anchors, nonce_factory=lambda: NONCE)
        await service.answer(
            scope,
            QUERY_EN,
            prompts=PROMPTS,
            retriever=StaticRetriever(await dense.retrieve(QUERY_EN)),
            technique_version="1.0.0",
            index_version=version,
            chat=Tracking(cite_where(FACT_EN, FACT_EN)),
            ledger=UsageLedger(),
            config=CONFIG,
            sink=only_delta,
        )

    with pytest.raises(ConnectionError):
        asyncio.run(go())
    assert closed == [True]
