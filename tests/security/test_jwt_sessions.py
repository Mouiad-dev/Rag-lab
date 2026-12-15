from __future__ import annotations

import base64
import json
import logging
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from rag_foundry_api import main
from rag_foundry_api.deps import get_clock
from rag_foundry_api.sessions import ACCESS_TTL, JwtSessionAuthenticator, issue_access_token
from rag_foundry_core.settings import Settings
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.users import User

pytestmark = pytest.mark.security

SECRET = "jwt-session-test-secret-with-more-than-32-bytes"
OTHER_SECRET = "jwt-session-other-secret-with-more-than-32-bytes"


def _tamper(token: str) -> str:
    """Change one signature character in the middle, so the signature is always wrong."""
    head, payload, sig = token.split(".")
    i = len(sig) // 2
    return f"{head}.{payload}.{sig[:i]}{'A' if sig[i] != 'A' else 'B'}{sig[i + 1 :]}"


ISSUER = "rag-foundry"
AUDIENCE = "rag-foundry-api"
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def make_user(**changes) -> User:
    user = User(
        id=str(uuid.uuid4()),
        tenant_id=str(uuid.uuid4()),
        username="alice",
        display_name="Alice Example",
        password_hash=PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("irrelevant test password"),
        role="member",
        project_ids=(str(uuid.uuid4()),),
        created_at=NOW - timedelta(days=1),
        password_changed_at=NOW - timedelta(days=1),
    )
    return replace(user, **changes)


class MemoryUow:
    def __init__(self, user: User, family_active: bool = True):
        self.user = user
        self.active = family_active

    async def __aenter__(self):
        return SimpleNamespace(users=self, refresh_tokens=self)

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def get(self, tenant_id: str, user_id: str):
        if (tenant_id, user_id) != (self.user.tenant_id, self.user.id):
            raise NotFoundError()
        return self.user

    async def family_active(self, tenant_id: str, family_id: str, now: datetime):
        return self.active


class MemoryFactory:
    def __init__(self, uow: MemoryUow):
        self.uow = uow

    def __call__(self, *, read_only: bool = False):
        return self.uow


@pytest.fixture
def fixed_clock():
    return lambda: NOW


@pytest.fixture
def api(monkeypatch, fixed_clock):
    user = make_user()
    memory = MemoryUow(user)

    @asynccontextmanager
    async def fake_open_container(settings, runtime):
        yield SimpleNamespace(uow=MemoryFactory(memory))

    monkeypatch.setattr(main, "open_container", fake_open_container)
    app = main.create_app(
        Settings(environment="test", auth_mode="tokens", jwt_secret=SECRET, jwt_issuer=ISSUER, jwt_audience=AUDIENCE)
    )
    app.dependency_overrides[get_clock] = lambda: fixed_clock
    with TestClient(app) as client:
        yield client, app, user, memory


def token_for(user: User, *, now: datetime = NOW, secret: str = SECRET, **claims) -> str:
    session_id = claims.pop("sid", str(uuid.uuid4()))
    payload = {
        "sub": user.id,
        "tid": user.tenant_id,
        "roles": [user.role],
        "projects": list(user.project_ids),
        "sid": session_id,
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int((now + ACCESS_TTL).timestamp()),
        "iss": ISSUER,
        "aud": AUDIENCE,
    }
    payload.update(claims)
    return jwt.encode(payload, secret, algorithm="HS256")


def call(client, credential):
    return client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {credential}"})


def test_fresh_session_uses_user_scope_and_me_profile(api):
    client, _, user, _ = api
    other_project = str(uuid.uuid4())
    signed, ttl = issue_access_token(user, str(uuid.uuid4()), NOW, SECRET, ISSUER, AUDIENCE)
    payload = jwt.decode(
        signed,
        SECRET,
        algorithms=["HS256"],
        audience=AUDIENCE,
        issuer=ISSUER,
        options={"verify_exp": False, "verify_iat": False},
    )
    payload["projects"].append(other_project)
    token = jwt.encode(payload, SECRET, algorithm="HS256")
    response = call(client, token)
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "session"
    assert body["project_ids"] == list(user.project_ids)
    assert body["must_change_password"] is False
    assert body["display_name"] == user.display_name
    assert ttl == 900


def test_expired_token_is_not_counted_by_limiter(api, fixed_clock, monkeypatch):
    client, _, user, _ = api
    token = token_for(user)
    client.app.dependency_overrides[get_clock] = lambda: lambda: NOW + timedelta(minutes=16)
    for _ in range(20):
        response = call(client, token)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "auth_expired"
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("bad_kind", ["signature", "other_secret", "none", "issuer", "audience", "missing_sid"])
def test_invalid_session_tokens_are_counted(api, bad_kind):
    client, _, user, _ = api
    if bad_kind == "signature":
        token = _tamper(token_for(user))
    elif bad_kind == "other_secret":
        token = token_for(user, secret=OTHER_SECRET)
    elif bad_kind == "none":
        token = jwt.encode({"sub": user.id}, key="", algorithm="none")
    elif bad_kind == "issuer":
        token = token_for(user, iss="wrong")
    elif bad_kind == "audience":
        token = token_for(user, aud="wrong")
    else:
        token = token_for(user, sid=None)
    response = call(client, token)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth_invalid"


def test_tenth_bad_signature_blocks_eleventh_request(api):
    client, _, user, _ = api
    token = _tamper(token_for(user))
    for _ in range(10):
        assert call(client, token).status_code == 401
    response = call(client, token)
    assert response.status_code == 429


@pytest.mark.parametrize("state", ["disabled", "revoked", "stale_password"])
def test_disabled_revoked_and_pre_password_change_sessions_are_rejected(api, state):
    client, _, user, memory = api
    if state == "disabled":
        memory.user = replace(user, disabled=True)
        token = token_for(user)
    elif state == "revoked":
        memory.active = False
        token = token_for(user)
    else:
        memory.user = replace(user, password_changed_at=NOW)
        token = token_for(user, now=NOW - timedelta(seconds=1))
    response = call(client, token)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth_invalid"


def test_iat_equal_to_password_change_time_is_accepted(api):
    client, _, user, memory = api
    memory.user = replace(user, password_changed_at=NOW)
    response = call(client, token_for(user))
    assert response.status_code == 200


@pytest.mark.parametrize(
    "settings",
    [
        Settings(environment="test", auth_mode="tokens"),
        Settings(environment="test", auth_mode="dev", jwt_secret=SECRET),
    ],
)
def test_jwt_authenticator_is_not_added_when_disabled(settings, monkeypatch):
    @asynccontextmanager
    async def fake_open_container(resolved, runtime):
        yield SimpleNamespace(uow=MemoryFactory(MemoryUow(make_user())))

    monkeypatch.setattr(main, "open_container", fake_open_container)
    app = main.create_app(settings)
    with TestClient(app):
        assert not any(isinstance(auth, JwtSessionAuthenticator) for auth in app.state.authenticators)


def test_jwt_and_secret_are_not_logged(api, caplog):
    client, _, user, _ = api
    token = token_for(user)
    caplog.set_level(logging.DEBUG)
    call(client, token)
    output = caplog.text
    assert token not in output
    assert SECRET not in output


def test_alg_none_header_is_rejected_without_decode_error(api):
    client, _, user, _ = api
    payload = {"sub": user.id, "tid": user.tenant_id}
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    response = call(client, f"{header}.{body}.")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth_invalid"
