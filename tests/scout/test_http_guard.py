import asyncio
import gzip
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from rag_foundry_scout.fetchers.http import GuardedClient, GuardedFetchError


class FakeClock:
    def __init__(self):
        self.value = datetime(2026, 11, 30, tzinfo=UTC)
        self.sleeps = []

    def __call__(self):
        return self.value

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        await asyncio.sleep(0)
        self.value += timedelta(seconds=seconds)


def run(coro):
    return asyncio.run(coro)


def client(handler, **kwargs):
    return GuardedClient({"example.org"}, 0, transport=httpx.MockTransport(handler), **kwargs)


@pytest.mark.parametrize(
    ("url", "code"),
    [("https://other.org/x", "host_not_allowed"), ("http://example.org/x", "https_required")],
)
def test_refuses_host_and_scheme(url, code):
    guarded = GuardedClient({"example.org"}, 0, transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    with pytest.raises(GuardedFetchError) as error:
        run(guarded.get(url))
    assert error.value.code == code


def test_refuses_redirect():
    guarded = client(lambda request: httpx.Response(302, headers={"Location": "https://example.org/next"}))
    with pytest.raises(GuardedFetchError) as error:
        run(guarded.get("https://example.org/start"))
    assert error.value.code == "redirect_refused"


def test_refuses_oversize_body():
    guarded = client(lambda request: httpx.Response(200, content=b"12345"), max_bytes=4)
    with pytest.raises(GuardedFetchError) as error:
        run(guarded.get("https://example.org/large"))
    assert error.value.code == "response_too_large"


def test_decompressed_gzip_bomb_is_capped():
    payload = gzip.compress(b"A" * 100_000)
    guarded = client(
        lambda request: httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=payload),
        max_bytes=100,
    )
    with pytest.raises(GuardedFetchError) as error:
        run(guarded.get("https://example.org/gzip"))
    assert error.value.code == "response_too_large"


def test_interval_waits_for_remaining_time_per_host():
    clock = FakeClock()
    guarded = GuardedClient(
        {"example.org"},
        3,
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        clock=clock,
        sleep=clock.sleep,
    )
    run(guarded.get("https://example.org/first"))
    clock.value += timedelta(seconds=1)
    run(guarded.get("https://example.org/second"))
    assert clock.sleeps == [2]


def test_user_agent_is_generic():
    seen = []
    guarded = client(lambda request: seen.append(request.headers["user-agent"]) or httpx.Response(200))
    run(guarded.get("https://example.org/"))
    assert seen == ["rag-foundry-scout"]


def test_concurrent_gets_to_one_host_are_serialised_and_spaced():
    clock = FakeClock()
    state = {"in_flight": 0, "max_in_flight": 0}
    starts = []

    async def handler(request):
        state["in_flight"] += 1
        state["max_in_flight"] = max(state["max_in_flight"], state["in_flight"])
        starts.append(clock.value)
        for _ in range(3):
            await asyncio.sleep(0)
        state["in_flight"] -= 1
        return httpx.Response(200)

    guarded = GuardedClient(
        {"example.org"},
        3,
        transport=httpx.MockTransport(handler),
        clock=clock,
        sleep=clock.sleep,
    )

    async def main():
        await asyncio.gather(*(guarded.get(f"https://example.org/{n}") for n in range(3)))

    run(main())
    assert state["max_in_flight"] == 1
    assert len(starts) == 3
    assert all((later - earlier).total_seconds() >= 3 for earlier, later in zip(starts, starts[1:], strict=False))
    assert clock.sleeps == [3, 3]
