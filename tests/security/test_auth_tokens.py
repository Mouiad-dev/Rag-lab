"""Token authenticator, bootstrap CLI and fail-closed chain (ADR-0030 D1-D4, RD3, RD5). Tokens are built at runtime."""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import Auth, AuthContext
from rag_foundry_api.auth_cli import main as auth_main
from rag_foundry_api.auth_rate_limit import FailedAuthLimiter
from rag_foundry_api.main import create_app
from rag_foundry_api.tokens import TOKEN_RE, TokenAuthenticator, digest, new_token
from rag_foundry_core.settings import Settings
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.auth import ApiToken
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

PROBE = "/_probe"
NOW = datetime(2030, 1, 1, tzinfo=UTC)


def _run(coro):
    return asyncio.run(coro)


def _row(public_id, sha, *, expires_at, role="member"):
    return ApiToken(
        id=str(uuid.uuid4()),
        public_id=public_id,
        sha256=sha,
        tenant_id=LOCAL_DEV_SCOPE.tenant_id,
        project_ids=(LOCAL_DEV_SCOPE.project_id,),
        actor_id="alice",
        role=role,
        created_by="admin",
        created_at=expires_at - timedelta(days=1),
        expires_at=expires_at,
    )


async def _store(factory, expires_at):
    token, public_id, sha = new_token()
    row = _row(public_id, sha, expires_at=expires_at)
    async with factory() as uow:
        await uow.tokens.create(row)
        await uow.commit()
    return token, row


def _probe_app(authenticator):
    app = create_app(Settings(environment="test", auth_mode="tokens", database_url=None))
    app.state.authenticators = (authenticator,)
    app.state.auth_limiter = FailedAuthLimiter(ip_limit=10_000, prefix_limit=10_000)

    @app.get(PROBE)
    async def _probe(auth: Auth) -> dict[str, str]:
        return {"actor": auth.actor_id, "mode": auth.mode, "roles": ",".join(sorted(auth.roles))}

    return app


def _get(client, token):
    return client.get(PROBE, headers={"Authorization": f"Bearer {token}"})


def test_new_token_matches_format_and_digest():
    token, public_id, sha = new_token()
    match = TOKEN_RE.fullmatch(token)
    assert match is not None and match.group(1) == public_id
    assert sha == digest(token)
    assert new_token()[0] != token


def test_valid_token_resolves():
    factory = InMemoryUnitOfWorkFactory()
    token, row = _run(_store(factory, datetime.now(UTC) + timedelta(days=1)))
    client = TestClient(_probe_app(TokenAuthenticator(factory)))
    response = _get(client, token)
    assert response.status_code == 200
    assert response.json() == {"actor": "alice", "mode": "token", "roles": "member"}
    assert row.sha256 != token


def test_unknown_and_wrong_format_tokens_fail():
    factory = InMemoryUnitOfWorkFactory()
    _run(_store(factory, datetime.now(UTC) + timedelta(days=1)))
    client = TestClient(_probe_app(TokenAuthenticator(factory)))
    unknown = new_token()[0]
    assert _get(client, unknown).status_code == 401
    assert _get(client, unknown[:-1]).status_code == 401
    assert _get(client, unknown.replace("ragf_", "other_", 1)).status_code == 401
    body = _get(client, unknown).json()
    assert body["error"]["code"] == "auth_invalid"


def test_expiry_boundary_is_exclusive():
    factory = InMemoryUnitOfWorkFactory()
    token, row = _run(_store(factory, NOW))
    before = TokenAuthenticator(factory, clock=lambda: NOW - timedelta(seconds=1))
    at = TokenAuthenticator(factory, clock=lambda: NOW)
    assert isinstance(_run(before.authenticate(token, NOW)), AuthContext)
    assert _run(at.authenticate(token, NOW)) is None


def test_revoked_token_fails_on_next_request_without_restart():
    factory = InMemoryUnitOfWorkFactory()
    token, row = _run(_store(factory, datetime.now(UTC) + timedelta(days=1)))
    client = TestClient(_probe_app(TokenAuthenticator(factory)))
    assert _get(client, token).status_code == 200

    async def revoke():
        async with factory() as uow:
            await uow.tokens.revoke(row.tenant_id, row.id, "admin", datetime.now(UTC))
            await uow.commit()

    _run(revoke())
    assert _get(client, token).status_code == 401


def test_lifespan_without_uow_leaves_chain_empty_and_fails_closed():
    app = create_app(Settings(environment="test", auth_mode="tokens", database_url=None))

    @app.get(PROBE)
    async def _probe(auth: Auth) -> dict[str, str]:
        return {"actor": auth.actor_id}

    with TestClient(app) as client:
        assert app.state.authenticators == ()
        response = client.get(PROBE, headers={"Authorization": f"Bearer {new_token()[0]}"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth_not_configured"


def test_cli_round_trip_prints_token_once_and_audits(capsys, caplog):
    factory = InMemoryUnitOfWorkFactory()
    with caplog.at_level(logging.DEBUG):
        assert auth_main(["bootstrap", "--days", "30"], factory=factory) == 0
    out, err = capsys.readouterr()
    token = out.strip()
    assert out == token + "\n"
    assert TOKEN_RE.fullmatch(token) is not None
    public_id = TOKEN_RE.fullmatch(token).group(1)
    assert public_id in err and token not in err
    assert token not in caplog.text

    ctx = _run(TokenAuthenticator(factory).authenticate(token, datetime.now(UTC)))
    assert ctx is not None
    assert ctx.tenant_id == LOCAL_DEV_SCOPE.tenant_id
    assert ctx.project_ids == (LOCAL_DEV_SCOPE.project_id,)
    assert ctx.roles == frozenset({"admin"}) and ctx.actor_id == "admin"

    async def audit():
        async with factory(read_only=True) as uow:
            return await uow.auth_audit.list(LOCAL_DEV_SCOPE.tenant_id)

    rows = _run(audit())
    assert [r.action for r in rows] == ["bootstrap"]
    assert token not in repr(rows)


@pytest.mark.parametrize("days", ["0", "366", "x"])
def test_cli_rejects_bad_days(days, capsys):
    with pytest.raises(SystemExit):
        auth_main(["bootstrap", "--days", days], factory=InMemoryUnitOfWorkFactory())
    assert "ragf_" not in capsys.readouterr().out


def test_token_never_logged_on_requests(caplog):
    factory = InMemoryUnitOfWorkFactory()
    token, _ = _run(_store(factory, datetime.now(UTC) + timedelta(days=1)))
    client = TestClient(_probe_app(TokenAuthenticator(factory)))
    with caplog.at_level(logging.DEBUG):
        _get(client, token)
        _get(client, new_token()[0])
    assert token not in caplog.text


def test_lifespan_with_uow_registers_token_authenticator(monkeypatch, capsys):
    factory = InMemoryUnitOfWorkFactory()

    @asynccontextmanager
    async def fake_container(settings, runtime):
        yield SimpleNamespace(uow=factory)

    monkeypatch.setattr("rag_foundry_api.main.open_container", fake_container)
    assert auth_main(["bootstrap"], factory=factory) == 0
    token = capsys.readouterr().out.strip()
    app = create_app(Settings(environment="test", auth_mode="tokens", database_url=None))

    @app.get(PROBE)
    async def _probe(auth: Auth) -> dict[str, str]:
        return {"actor": auth.actor_id}

    with TestClient(app) as client:
        assert isinstance(app.state.authenticators[0], TokenAuthenticator)
        assert _get(client, token).status_code == 200
        assert _get(client, new_token()[0]).status_code == 401
        assert client.get(PROBE).json()["error"]["code"] == "auth_required"


@pytest.mark.parametrize(
    "extra",
    [["--actor", "local-dev"], ["--project", "not-a-uuid"], ["--actor", "Bad Actor"]],
)
def test_cli_rejects_invalid_input_with_exit_2_and_no_stdout(extra, capsys):
    assert auth_main(["bootstrap", *extra], factory=InMemoryUnitOfWorkFactory()) == 2
    assert capsys.readouterr().out == ""


def test_cli_two_projects_are_both_on_the_token(capsys):
    factory = InMemoryUnitOfWorkFactory()
    second = str(uuid.uuid4())
    assert auth_main(["bootstrap", "--project", LOCAL_DEV_SCOPE.project_id, "--project", second], factory=factory) == 0
    token = capsys.readouterr().out.strip()
    ctx = _run(TokenAuthenticator(factory).authenticate(token, datetime.now(UTC)))
    assert ctx is not None and ctx.project_ids == (LOCAL_DEV_SCOPE.project_id, second)
