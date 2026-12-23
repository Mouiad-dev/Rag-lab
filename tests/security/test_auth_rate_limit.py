"""Failed-auth rate limiting (ADR-0030 D8, RD4): counts auth_invalid only, uniform 429, bounded memory."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from rag_foundry_api.auth import Auth
from rag_foundry_api.auth_rate_limit import FailedAuthLimiter
from rag_foundry_api.main import create_app
from rag_foundry_api.tokens import TOKEN_RE, TokenAuthenticator, new_token
from rag_foundry_core.settings import Settings
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.auth import ApiToken
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

PROBE = "/_probe"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _app(clock, *, authenticators=True, factory=None, **limits):
    app = create_app(Settings(environment="test", auth_mode="tokens", database_url=None))
    factory = factory or InMemoryUnitOfWorkFactory()
    app.state.authenticators = (TokenAuthenticator(factory),) if authenticators else ()
    app.state.auth_limiter = FailedAuthLimiter(clock, **limits)

    @app.get(PROBE)
    async def _probe(auth: Auth) -> dict[str, str]:
        return {"actor": auth.actor_id}

    return app


def _get(client, token=None, headers=None):
    h = dict(headers or {})
    if token is not None:
        h["Authorization"] = f"Bearer {token}"
    return client.get(PROBE, headers=h)


def _client(app, ip="10.0.0.1"):
    return TestClient(app, client=(ip, 50000))


def _body(response):
    error = dict(response.json()["error"])
    error.pop("request_id")
    return error


def test_eleventh_invalid_from_one_ip_is_429_then_unblocks():
    clock = _Clock()
    client = _client(_app(clock))
    for _ in range(10):
        assert _get(client, new_token()[0]).status_code == 401
    blocked = _get(client, new_token()[0])
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "auth_rate_limited"
    assert blocked.json()["error"]["retryable"] is True
    assert blocked.headers["retry-after"] == "60"
    clock.now += 59
    assert _get(client, new_token()[0]).status_code == 429
    clock.now += 2
    assert _get(client, new_token()[0]).status_code == 401


def test_missing_header_never_counts_or_blocks():
    client = _client(_app(_Clock()))
    for _ in range(20):
        response = _get(client)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "auth_required"
    assert _get(client, new_token()[0]).status_code == 401


def test_not_configured_is_never_counted():
    app = _app(_Clock(), authenticators=False)
    client = _client(app)
    for _ in range(20):
        response = _get(client, new_token()[0])
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "auth_not_configured"
    assert app.state.auth_limiter.key_count() == 0


def test_five_failures_on_one_prefix_block_from_other_ips():
    clock = _Clock()
    app = _app(clock)
    token = new_token()[0]
    for i in range(5):
        assert _get(_client(app, f"10.0.1.{i}"), token).status_code == 401
    other_ip = _client(app, "10.0.9.9")
    blocked = _get(other_ip, token)
    assert blocked.status_code == 429
    assert "retry-after" in blocked.headers
    # a different prefix from the same fresh IP is unaffected
    assert _get(other_ip, new_token()[0]).status_code == 401


def test_unknown_and_revoked_prefix_give_identical_429():
    factory = InMemoryUnitOfWorkFactory()
    raw, public_id, sha = new_token()
    now = datetime.now(UTC)
    row = ApiToken(
        id=str(uuid.uuid4()),
        public_id=public_id,
        sha256=sha,
        tenant_id=LOCAL_DEV_SCOPE.tenant_id,
        project_ids=(LOCAL_DEV_SCOPE.project_id,),
        actor_id="alice",
        role="member",
        created_by="admin",
        created_at=now,
        expires_at=now + timedelta(days=1),
    )
    asyncio.run(factory.tokens.create(row))
    asyncio.run(factory.tokens.revoke(row.tenant_id, row.id, "admin", now))
    app = _app(_Clock(), factory=factory)
    unknown = new_token()[0]
    # same public_id, wrong secret part: exists-but-revoked row vs a never-stored prefix
    revoked_wrong = raw[:-1] + ("A" if raw[-1] != "A" else "B")
    assert TOKEN_RE.fullmatch(revoked_wrong)
    responses = []
    for i, token in enumerate((unknown, revoked_wrong)):
        client = _client(app, f"10.0.2.{i}")
        for _ in range(5):
            assert _get(client, token).status_code == 401
        responses.append(_get(client, token))
    assert [r.status_code for r in responses] == [429, 429]
    assert _body(responses[0]) == _body(responses[1])
    assert responses[0].headers["retry-after"] == responses[1].headers["retry-after"]
    assert responses[0].content.replace(responses[0].json()["error"]["request_id"].encode(), b"") == responses[
        1
    ].content.replace(responses[1].json()["error"]["request_id"].encode(), b"")


def test_lru_eviction_bounds_keys():
    limiter = FailedAuthLimiter(_Clock(), max_keys=50)
    for i in range(500):
        limiter.record_failure(f"ip-{i}", f"pfx{i:05d}")
    assert limiter.key_count() <= 100  # at most max_keys per kind
    limiter.record_failure("ip-0", None)
    assert limiter.key_count() <= 100


def test_x_forwarded_for_is_ignored():
    app = _app(_Clock())
    client = _client(app)
    for i in range(10):
        assert _get(client, new_token()[0], {"X-Forwarded-For": f"9.9.9.{i}"}).status_code == 401
    assert _get(client, new_token()[0], {"X-Forwarded-For": "8.8.8.8"}).status_code == 429


def test_success_does_not_reset_counters():
    factory = InMemoryUnitOfWorkFactory()
    raw, public_id, sha = new_token()
    now = datetime.now(UTC)
    row = ApiToken(
        id=str(uuid.uuid4()),
        public_id=public_id,
        sha256=sha,
        tenant_id=LOCAL_DEV_SCOPE.tenant_id,
        project_ids=(LOCAL_DEV_SCOPE.project_id,),
        actor_id="alice",
        role="member",
        created_by="admin",
        created_at=now,
        expires_at=now + timedelta(days=1),
    )
    asyncio.run(factory.tokens.create(row))
    client = _client(_app(_Clock(), factory=factory))
    for _ in range(9):
        _get(client, new_token()[0])
    assert _get(client, raw).status_code == 200
    assert _get(client, new_token()[0]).status_code == 401  # 10th failure
    assert _get(client, raw).status_code == 429


def test_token_never_logged(caplog):
    client = _client(_app(_Clock()))
    tokens = [new_token()[0] for _ in range(12)]
    with caplog.at_level(logging.DEBUG):
        for token in tokens:
            _get(client, token)
    for token in tokens:
        assert token not in caplog.text


def test_sliding_window_drops_old_failures():
    clock = _Clock()
    client = _client(_app(clock))
    for _ in range(9):
        assert _get(client, new_token()[0]).status_code == 401
    clock.now += 61
    for _ in range(2):
        assert _get(client, new_token()[0]).status_code == 401
    assert _get(client, new_token()[0]).status_code == 401


def test_retry_after_never_exceeds_the_block_when_the_clock_does_not_move():
    # At this clock value (now + 60) - now is slightly more than 60 in floating point.
    now = 4.111
    assert (now + 60) - now > 60
    limiter = FailedAuthLimiter(clock=lambda: now, prefix_limit=1)
    limiter.record_failure("192.0.2.1", "prefix")
    assert limiter.check("192.0.2.1", "prefix") == 60
