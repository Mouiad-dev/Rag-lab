"""Direct Ollama adapters over HTTP (httpx, optional extra `rag-foundry-providers[ollama]`).

Request and response fields follow https://github.com/ollama/ollama/blob/v0.40.13/docs/api.md
(`POST /api/embed`, `POST /api/chat`), read 2026-11-02.

Tool calling (P8.6-04) verified 2026-12-04 against https://github.com/ollama/ollama/blob/main/docs/api.md
and a real Ollama 0.40.19 server: request `tools` = [{"type": "function", "function": {name, description,
parameters}}]; reply `message.tool_calls[].function.{name, arguments}` with `arguments` an object (an `id`
is returned by 0.40.19 but not documented); `done_reason` is "stop" when tools are called; assistant
`tool_calls` are echoed back as {"function": {name, arguments}} and results sent as
{"role": "tool", "content", "tool_name"}; `POST /api/show` returns `capabilities` (a list, containing
"tools" for gemma4:e4b; observed on the server, not described in api.md). `think: false` is accepted with
tools. `format` together with tools is not documented, so the adapter refuses that combination.
"""

import json
import math
import time
from collections.abc import AsyncIterator, Sequence
from decimal import Decimal
from typing import Any, Literal

from rag_foundry_providers.adapters._ollama_http import (
    estimate_tokens,
    load_httpx,
    map_http_error,
    post_json,
    status_error,
)
from rag_foundry_providers.capabilities import Capabilities, Capability, ModelKind, ModelProfile
from rag_foundry_providers.errors import (
    CapabilityProblem,
    MissingCapabilityError,
    ProviderCallError,
    ProviderError,
    UnsupportedRequestError,
)
from rag_foundry_providers.messages import (
    ChatChunk,
    ChatMessage,
    ChatRequest,
    ChatResult,
    EmbeddingResult,
    RawCompletionRequest,
    RawCompletionResult,
    TokenLogprob,
    ToolCall,
)
from rag_foundry_providers.ports import check_chat_request
from rag_foundry_providers.structured import check_schema_subset, validate_instance
from rag_foundry_providers.usage import (
    Clock,
    Operation,
    ProviderTimings,
    TokenSource,
    Usage,
    estimate_cost,
    measure_latency_ms,
)


def ollama_embedding_profile(id: str = "local-embed", model: str = "bge-m3") -> ModelProfile:
    """Profile for bge-m3 on Ollama: 1024 dims, 8192 context (docs/plan/FREE_MODELS.md)."""
    zero = Decimal("0")  # no per-token fee; hardware cost not modelled
    return ModelProfile(
        id=id,
        provider="ollama",
        model=model,
        kind=ModelKind.EMBEDDING,
        capabilities=Capabilities(
            token_embeddings=False,
            multivector=False,
            local=True,
            context_window=8192,
            embedding_dim=1024,
        ),
        cost_per_mtok_in=zero,
        cost_per_mtok_out=zero,
    )


class OllamaEmbeddingModel:
    """EmbeddingModel on Ollama `POST /api/embed`. Dense vectors only, no retries.

    `input_type` is accepted and ignored: bge-m3 has no query/document prefix.
    Requests send `truncate: false`, so Ollama refuses over-long input instead of cutting it.
    api.md documents that error but not its status or body, so it surfaces as `bad_response`.
    """

    def __init__(
        self,
        profile: ModelProfile,
        *,
        api_base: str,
        timeout_s: float = 60.0,
        transport: Any = None,
        clock: Clock = time.perf_counter,
    ) -> None:
        self.profile = profile
        self._api_base = api_base
        self._timeout_s = timeout_s
        self._transport = transport
        self._clock = clock

    async def embed(
        self, texts: Sequence[str], *, input_type: Literal["document", "query"] = "document"
    ) -> EmbeddingResult:
        start = self._clock()
        if not texts:
            return EmbeddingResult(vectors=(), usage=self._usage(0, TokenSource.ESTIMATED, start))
        body = await post_json(
            self._api_base,
            "/api/embed",
            {"model": self.profile.model, "input": list(texts), "truncate": False},
            timeout_s=self._timeout_s,
            transport=self._transport,
            profile_id=self.profile.id,
        )
        vectors = self._validate(body, len(texts))
        count = body.get("prompt_eval_count")
        if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
            tokens, source = count, TokenSource.PROVIDER
        else:
            tokens, source = sum(estimate_tokens(t) for t in texts), TokenSource.ESTIMATED
        return EmbeddingResult(vectors=vectors, usage=self._usage(tokens, source, start))

    def _usage(self, tokens: int, source: TokenSource, start: float) -> Usage:
        return Usage(
            profile_id=self.profile.id,
            provider=self.profile.provider,
            model=self.profile.model,
            operation=Operation.EMBED,
            input_tokens=tokens,
            output_tokens=0,
            token_source=source,
            latency_ms=measure_latency_ms(self._clock, start),
            estimated_cost_usd=estimate_cost(self.profile, tokens, 0),
        )

    def _validate(self, body: dict[str, Any], expected: int) -> tuple[tuple[float, ...], ...]:
        embeddings = body.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != expected:
            raise ProviderCallError(self.profile.id, "bad_response")
        dim = self.profile.capabilities.embedding_dim
        out: list[tuple[float, ...]] = []
        for vec in embeddings:
            if not isinstance(vec, list) or len(vec) != dim:
                raise ProviderCallError(self.profile.id, "bad_response")
            for v in vec:
                if isinstance(v, bool) or not isinstance(v, int | float):
                    raise ProviderCallError(self.profile.id, "bad_response")
                try:
                    finite = math.isfinite(v)
                except OverflowError:  # huge JSON integer
                    finite = False
                if not finite:
                    raise ProviderCallError(self.profile.id, "bad_response")
            try:
                out.append(tuple(float(v) for v in vec))
            except OverflowError as exc:
                raise ProviderCallError(self.profile.id, "bad_response") from exc
        return tuple(out)


# gemma4:e4b supports up to 131072 tokens ("128K" = 128 * 1024; docs/plan/FREE_MODELS.md). The default
# profile declares an effective window of 8192 that fits a 6 GB GPU (RTX 3060); the adapter sends it as
# options.num_ctx so Ollama does not silently truncate to its own default (2048).
GEMMA4_E4B_MAX_CONTEXT = 131072
DEFAULT_CHAT_CONTEXT = 8192


def ollama_chat_profile(
    id: str = "local-chat",
    model: str = "gemma4:e4b",
    *,
    context_window: int = DEFAULT_CHAT_CONTEXT,
    tool_calling: bool = False,
) -> ModelProfile:
    """Profile for gemma4:e4b on Ollama chat.

    `context_window` is the effective window sent as `options.num_ctx` (default 8192; the model
    maximum is 131072). Tools are implemented by the adapter: pass `tool_calling=True` only for a model
    whose `/api/show` capabilities include `tools` (see `ollama_model_capabilities`); the default stays
    False. `structured_output` is implemented too but is declared through config/profile updates, not
    here. Vision is not implemented and stays False.
    """
    zero = Decimal("0")  # no per-token fee; hardware cost not modelled
    return ModelProfile(
        id=id,
        provider="ollama",
        model=model,
        kind=ModelKind.CHAT,
        capabilities=Capabilities(
            streaming=True,
            tool_calling=tool_calling,
            structured_output=False,
            vision=False,
            local=True,
            context_window=context_window,
        ),
        cost_per_mtok_in=zero,
        cost_per_mtok_out=zero,
        cost_per_mtok_cache_read=zero,
    )


def ollama_raw_completion_profile(
    id: str = "local-raw-logprobs", model: str = "selfrag-local", *, context_window: int = 2048
) -> ModelProfile:
    """Opt-in profile for Ollama models verified to support raw completion logprobs."""
    zero = Decimal("0")
    return ModelProfile(
        id=id,
        provider="ollama",
        model=model,
        kind=ModelKind.CHAT,
        capabilities=Capabilities(raw_logprobs=True, local=True, context_window=context_window),
        cost_per_mtok_in=zero,
        cost_per_mtok_out=zero,
    )


async def ollama_model_capabilities(
    api_base: str, model: str, *, timeout_s: float = 10, transport: Any = None
) -> frozenset[str]:
    """Capabilities a model reports on `POST /api/show` (for example `tools`, `vision`)."""
    body = await post_json(
        api_base,
        "/api/show",
        {"model": model},
        timeout_s=timeout_s,
        transport=transport,
        profile_id=model,
    )
    caps = body.get("capabilities")
    if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
        raise ProviderCallError(model, "bad_response")
    return frozenset(caps)


def _count(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _ns_to_ms(value: Any) -> float | None:
    ns = _count(value)
    return None if ns is None else ns / 1_000_000


def _timings(obj: dict[str, Any]) -> ProviderTimings | None:
    fields = {
        "total_ms": _ns_to_ms(obj.get("total_duration")),
        "load_ms": _ns_to_ms(obj.get("load_duration")),
        "prefill_ms": _ns_to_ms(obj.get("prompt_eval_duration")),
        "decode_ms": _ns_to_ms(obj.get("eval_duration")),
    }
    if all(v is None for v in fields.values()):
        return None
    return ProviderTimings(**fields)


class OllamaChatModel:
    """ChatModel on Ollama `POST /api/chat` (complete and NDJSON stream). No retries.

    Sends `think: false` (documented in api.md) so thinking text is never returned as the answer,
    and `options.num_ctx` from the profile. Structured requests use the API `format` schema field.
    """

    def __init__(
        self,
        profile: ModelProfile,
        *,
        api_base: str,
        timeout_s: float = 120.0,
        transport: Any = None,
        clock: Clock = time.perf_counter,
    ) -> None:
        unsupported = [name for name in ("vision",) if getattr(profile.capabilities, name) is True]
        if unsupported:
            raise ProviderError(f"OllamaChatModel does not implement {unsupported} (profile '{profile.id}')")
        self.profile = profile
        self._api_base = api_base
        self._timeout_s = timeout_s
        self._transport = transport
        self._clock = clock

    def _payload(self, request: ChatRequest, *, stream: bool) -> dict[str, Any]:
        if request.response_schema is not None:
            try:
                check_schema_subset(request.response_schema)
            except ValueError as exc:
                raise UnsupportedRequestError(f"profile '{self.profile.id}': response_schema {exc}") from None
        if request.tools and request.response_schema is not None:
            raise UnsupportedRequestError(f"profile '{self.profile.id}': tools with response_schema are not supported")
        options: dict[str, Any] = {}
        if self.profile.capabilities.context_window is not None:
            options["num_ctx"] = self.profile.capabilities.context_window
        if request.max_output_tokens is not None:
            options["num_predict"] = request.max_output_tokens
        if request.temperature is not None:
            options["temperature"] = request.temperature
        payload: dict[str, Any] = {
            "model": self.profile.model,
            "messages": [self._message(m) for m in request.messages],
            "stream": stream,
            "think": False,
        }
        if options:
            payload["options"] = options
        if request.response_schema is not None:
            payload["format"] = request.response_schema
        if request.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.parameters_schema},
                }
                for t in request.tools
            ]
        return payload

    @staticmethod
    def _message(m: ChatMessage) -> dict[str, Any]:
        out: dict[str, Any] = {"role": m.role, "content": m.content}
        if m.tool_calls:
            out["tool_calls"] = [{"function": {"name": c.name, "arguments": c.arguments}} for c in m.tool_calls]
        if m.tool_name is not None:
            out["tool_name"] = m.tool_name
        return out

    def _tool_calls(self, obj: dict[str, Any], request: ChatRequest, usage: Usage) -> tuple[ToolCall, ...]:
        raw = obj["message"].get("tool_calls")
        if raw is None:
            return ()
        declared = {t.name for t in request.tools}
        if not isinstance(raw, list):
            raise ProviderCallError(self.profile.id, "bad_response", usage=usage)
        calls: list[ToolCall] = []
        for i, item in enumerate(raw):
            function = item.get("function") if isinstance(item, dict) else None
            if not isinstance(function, dict):
                raise ProviderCallError(self.profile.id, "bad_response", usage=usage)
            name = function.get("name")
            args = function.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except (ValueError, RecursionError):
                    args = None
            if not isinstance(name, str) or name not in declared or not isinstance(args, dict):
                raise ProviderCallError(self.profile.id, "bad_response", usage=usage)
            server_id = item.get("id")
            call_id = server_id if isinstance(server_id, str) and server_id else f"call_{i}"
            calls.append(ToolCall(id=call_id, name=name, arguments=args))
        return tuple(calls)

    def _bad(self) -> ProviderCallError:
        return ProviderCallError(self.profile.id, "bad_response")

    def _content(self, obj: dict[str, Any]) -> str:
        message = obj.get("message")
        if not isinstance(message, dict):
            raise self._bad()
        content = message.get("content")
        if not isinstance(content, str):
            raise self._bad()
        return content

    def _finish(self, obj: dict[str, Any]) -> Literal["stop", "length"]:
        reason = obj.get("done_reason")
        if reason == "stop":
            return "stop"
        if reason == "length":
            return "length"
        raise self._bad()

    def _usage(self, obj: dict[str, Any], request: ChatRequest, text: str, op: Operation, start: float) -> Usage:
        tokens_in = _count(obj.get("prompt_eval_count"))
        tokens_out = _count(obj.get("eval_count"))
        if tokens_in is not None and tokens_out is not None:
            source = TokenSource.PROVIDER
        else:
            tokens_in = sum(estimate_tokens(m.content) for m in request.messages)
            tokens_out = estimate_tokens(text)
            source = TokenSource.ESTIMATED
        # Whether prompt_eval_count includes cached tokens is undocumented; Ollama cost is 0, so
        # nothing is charged twice; the P7.4-11 live run records both raw values.
        cached_raw = _count(obj.get("prompt_eval_cached_count"))
        cached = cached_raw or 0
        return Usage(
            profile_id=self.profile.id,
            provider=self.profile.provider,
            model=self.profile.model,
            operation=op,
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            cache_read_input_tokens=cached,
            cache_read_reported=cached_raw is not None,
            token_source=source,
            latency_ms=measure_latency_ms(self._clock, start),
            estimated_cost_usd=estimate_cost(self.profile, tokens_in, tokens_out, cache_read_tokens=cached),
            timings=_timings(obj),
        )

    async def complete(self, request: ChatRequest) -> ChatResult:
        check_chat_request(self.profile, request, streaming=False)
        start = self._clock()
        body = await post_json(
            self._api_base,
            "/api/chat",
            self._payload(request, stream=False),
            timeout_s=self._timeout_s,
            transport=self._transport,
            profile_id=self.profile.id,
        )
        if "error" in body or body.get("done") is not True:
            raise self._bad()
        text = self._content(body)
        if request.tools:
            tool_usage = self._usage(body, request, text, Operation.CHAT, start)
            calls = self._tool_calls(body, request, tool_usage)
            if calls:
                return ChatResult(text=text, tool_calls=calls, finish_reason="tool_calls", usage=tool_usage)
        finish = self._finish(body)
        usage = self._usage(body, request, text, Operation.CHAT, start)
        if request.response_schema is not None:
            try:
                value = json.loads(text, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
                valid = isinstance(value, dict) and validate_instance(request.response_schema, value)
            except (ValueError, RecursionError):
                valid = False
                value = None
            if not valid:
                raise ProviderCallError(self.profile.id, "invalid_structured_output", usage=usage)
            return ChatResult(text=text, structured=value, finish_reason=finish, usage=usage)
        return ChatResult(
            text=text,
            finish_reason=finish,
            usage=usage,
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[ChatChunk]:
        check_chat_request(self.profile, request, streaming=True)
        if request.response_schema is not None:
            raise UnsupportedRequestError("structured output is not supported on streaming requests")
        if request.tools:
            raise UnsupportedRequestError("tools are not supported on streaming requests")
        httpx = load_httpx()
        start = self._clock()
        pid = self.profile.id
        client = None
        response = None
        try:
            try:
                # Built inside the mapped try: a malformed api_base raises InvalidURL here.
                client = httpx.AsyncClient(
                    base_url=self._api_base, transport=self._transport, trust_env=False, follow_redirects=False
                )
                http_request = client.build_request(
                    "POST",
                    "/api/chat",
                    json=self._payload(request, stream=True),
                    timeout=httpx.Timeout(self._timeout_s),
                )
                response = await client.send(http_request, stream=True)
                error = status_error(pid, response.status_code)
                if error is not None:
                    raise error
                parts: list[str] = []
                final: dict[str, Any] | None = None
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except (ValueError, RecursionError) as exc:
                        raise self._bad() from exc
                    if not isinstance(obj, dict) or "error" in obj:
                        raise self._bad()
                    delta = self._content(obj)
                    done = obj.get("done")
                    if done is not True and done is not False:
                        raise self._bad()
                    if delta:
                        parts.append(delta)
                        yield ChatChunk(delta=delta)
                    if done:
                        final = obj
                        break
            except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError) as exc:
                raise map_http_error(httpx, exc, pid) from exc
            if final is None:
                raise self._bad()
            finish = self._finish(final)
            usage = self._usage(final, request, "".join(parts), Operation.CHAT_STREAM, start)
        finally:
            if response is not None:
                await response.aclose()
            if client is not None:
                await client.aclose()
        yield ChatChunk(delta="", usage=usage, finish_reason=finish)


class OllamaRawCompletionModel:
    """RawCompletionModel on Ollama `POST /api/generate` with token logprobs."""

    def __init__(
        self,
        profile: ModelProfile,
        *,
        api_base: str,
        timeout_s: float = 120.0,
        transport: Any = None,
        clock: Clock = time.perf_counter,
    ) -> None:
        self.profile = profile
        self._api_base = api_base
        self._timeout_s = timeout_s
        self._transport = transport
        self._clock = clock

    def _bad(self) -> ProviderCallError:
        return ProviderCallError(self.profile.id, "bad_response")

    @staticmethod
    def _number(value: Any) -> float | None:
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        try:
            number = float(value)
        except OverflowError:
            return None
        # A log probability cannot be positive; tolerate tiny rounding above zero only.
        return number if math.isfinite(number) and number <= 1e-6 else None

    def _tokens(self, body: dict[str, Any]) -> tuple[TokenLogprob, ...]:
        entries = body.get("logprobs")
        if not isinstance(entries, list):
            raise self._bad()
        parsed: list[TokenLogprob] = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("token"), str):
                raise self._bad()
            logprob = self._number(entry.get("logprob"))
            alternatives = entry.get("top_logprobs")
            if logprob is None or not isinstance(alternatives, list):
                raise self._bad()
            top: list[tuple[str, float]] = []
            for alternative in alternatives:
                if not isinstance(alternative, dict) or not isinstance(alternative.get("token"), str):
                    raise self._bad()
                alt_logprob = self._number(alternative.get("logprob"))
                if alt_logprob is None:
                    raise self._bad()
                top.append((alternative["token"], alt_logprob))
            parsed.append(TokenLogprob(token=entry["token"], logprob=logprob, top=tuple(top)))
        return tuple(parsed)

    def _usage(self, body: dict[str, Any], request: RawCompletionRequest, text: str, start: float) -> Usage:
        tokens_in = _count(body.get("prompt_eval_count"))
        tokens_out = _count(body.get("eval_count"))
        if tokens_in is not None and tokens_out is not None:
            source = TokenSource.PROVIDER
        else:
            source = TokenSource.ESTIMATED
            tokens_in = estimate_tokens(request.prompt)
            tokens_out = estimate_tokens(text)
        return Usage(
            profile_id=self.profile.id,
            provider=self.profile.provider,
            model=self.profile.model,
            operation=Operation.CHAT,
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            token_source=source,
            latency_ms=measure_latency_ms(self._clock, start),
            estimated_cost_usd=estimate_cost(self.profile, tokens_in, tokens_out),
            timings=_timings(body),
        )

    async def complete_raw(self, request: RawCompletionRequest) -> RawCompletionResult:
        if self.profile.declared(Capability.RAW_LOGPROBS) is not True:
            raise MissingCapabilityError(
                (
                    CapabilityProblem(
                        stage=None,
                        profile_id=self.profile.id,
                        capability=Capability.RAW_LOGPROBS.value,
                        declared=self.profile.declared(Capability.RAW_LOGPROBS),
                    ),
                )
            )
        if request.top_logprobs > 20:
            raise ProviderCallError(self.profile.id, "invalid_request")
        options: dict[str, Any] = {
            "temperature": request.temperature,
            "top_p": request.top_p,
            "top_k": request.top_k,
            "num_predict": request.max_output_tokens,
        }
        if self.profile.capabilities.context_window is not None:
            options["num_ctx"] = self.profile.capabilities.context_window
        if request.stop:
            options["stop"] = list(request.stop)
        start = self._clock()
        body = await post_json(
            self._api_base,
            "/api/generate",
            {
                "model": self.profile.model,
                "prompt": request.prompt,
                "raw": True,
                "logprobs": True,
                "top_logprobs": request.top_logprobs,
                "stream": False,
                "options": options,
            },
            timeout_s=self._timeout_s,
            transport=self._transport,
            profile_id=self.profile.id,
        )
        if "error" in body or body.get("done") is not True:
            raise self._bad()
        text = body.get("response")
        reason = body.get("done_reason")
        if not isinstance(text, str) or reason not in ("stop", "length"):
            raise self._bad()
        tokens = self._tokens(body)
        return RawCompletionResult(
            text=text,
            tokens=tokens,
            finish_reason=reason,
            usage=self._usage(body, request, text, start),
        )
