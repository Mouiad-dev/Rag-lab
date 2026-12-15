from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from pydantic import SecretStr
from rag_foundry_api import deps
from rag_foundry_api.auth_rate_limit import FailedAuthLimiter
from rag_foundry_api.login import _COOKIE
from rag_foundry_api.main import create_app
from rag_foundry_api.passwords import PasswordService
from rag_foundry_api.sessions import JwtSessionAuthenticator
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import new_id
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_domain.users import User

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
SECRET = "test-only-session-secret-0123456789abcdef"
PASSWORD = "a strong test password"
CSRF = {"X-RAG-Foundry-CSRF": "1"}
BASE = "/api/v1/auth"


class CheapHasher:
    def __init__(self) -> None:
        self.verifications: list[tuple[str, str]] = []

    def hash(self, password: str) -> str:
        return "$argon2id$test$strong" if password == PASSWORD else "$argon2id$dummy$hash"

    def verify(self, stored_hash: str, password: str) -> bool:
        self.verifications.append((stored_hash, password))
        return password == PASSWORD and not stored_hash.startswith("$argon2id$dummy$")

    def check_needs_rehash(self, stored_hash: str) -> bool:
        return stored_hash.endswith("weak")


class World:
    def __init__(self, *, weak_hash: bool = False, factory=None) -> None:
        self.uow = factory or InMemoryUnitOfWorkFactory()
        self.now = NOW
        self.hasher = CheapHasher()
        self.passwords = PasswordService(self.hasher)
        self.user = User(
            id=new_id(),
            tenant_id=new_id(),
            username="alice",
            display_name="Alice",
            password_hash="$argon2id$test$weak" if weak_hash else "$argon2id$test$strong",
            project_ids=(new_id(),),
            created_at=NOW,
            password_changed_at=NOW,
        )
        asyncio.run(self.uow.users.create(self.user))
        self.app = create_app(
            Settings(environment="test", auth_mode="tokens", jwt_secret=SecretStr(SECRET))
        )
        self.app.dependency_overrides[deps.get_container] = lambda: None
        self.app.dependency_overrides[deps.get_uow] = lambda: self.uow
        self.app.dependency_overrides[deps.get_clock] = lambda: lambda: self.now
        self.app.state.password_service = self.passwords
        self.app.state.login_limiter = FailedAuthLimiter()
        self.app.state.authenticators = (
            JwtSessionAuthenticator(self.uow, SECRET, "rag-foundry", "rag-foundry-api"),
        )

    def client(self, host: str = "testserver", *, raise_server_exceptions: bool = True) -> TestClient:
        return TestClient(self.app, base_url=f"https://{host}", raise_server_exceptions=raise_server_exceptions)

    def login(self, client: TestClient, **overrides):
        body = {"username": "alice", "password": PASSWORD, **overrides}
        return client.post(BASE + "/login", json=body, headers=CSRF)


def _cookie(response) -> str:
    match = re.search(r"(?:^|, )ragf_refresh=([^;,]+)", response.headers["set-cookie"])
    assert match is not None
    return match.group(1)


def _error_without_request_id(response):
    body = response.json()
    body["error"].pop("request_id")
    return body


def test_login_ok_cookie_and_session_access():
    world = World()
    client = world.client()
    response = world.login(client)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"access_token", "token_type", "expires_in", "must_change_password"}
    assert body["token_type"] == "bearer" and body["expires_in"] == 900
    assert body["must_change_password"] is False
    assert response.headers["cache-control"] == "no-store"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie
    assert "SameSite=Strict" in cookie and "Path=/api/v1/auth" in cookie
    assert "Max-Age" not in cookie
    me = client.get(BASE + "/me", headers={"Authorization": "Bearer " + body["access_token"]})
    assert me.status_code == 200 and me.json()["actor_id"] == "alice"


def test_login_persistent_cookie_has_seven_day_max_age():
    world = World()
    response = world.login(world.client(), stay_signed_in=True)
    assert response.status_code == 200
    assert "Max-Age=604800" in response.headers["set-cookie"]


def test_login_failures_are_identical_and_verify_work_is_balanced():
    world = World()
    client = world.client()
    wrong = client.post(BASE + "/login", json={"username": "alice", "password": "wrong"}, headers=CSRF)
    asyncio.run(world.uow.users.set_disabled(world.user.tenant_id, world.user.id, True))
    disabled = client.post(BASE + "/login", json={"username": "alice", "password": PASSWORD}, headers=CSRF)
    unknown = client.post(BASE + "/login", json={"username": "nobody", "password": PASSWORD}, headers=CSRF)
    assert wrong.status_code == disabled.status_code == unknown.status_code == 401
    assert _error_without_request_id(wrong) == _error_without_request_id(disabled) == _error_without_request_id(unknown)
    assert wrong.json()["error"]["code"] == "login_failed"
    assert any(stored == world.user.password_hash for stored, _ in world.hasher.verifications)
    assert any(stored.startswith("$argon2id$dummy$") for stored, _ in world.hasher.verifications)
    assert sum(stored == world.user.password_hash for stored, _ in world.hasher.verifications) == 2


def test_login_rate_limits_username_across_ips_and_ip_across_usernames():
    world = World()
    client = world.client("client-one")
    for _ in range(5):
        result = client.post(BASE + "/login", json={"username": "alice", "password": "wrong"}, headers=CSRF)
        assert result.status_code == 401
    blocked_other_ip = world.client("client-two").post(
        BASE + "/login", json={"username": "alice", "password": "wrong"}, headers=CSRF
    )
    assert blocked_other_ip.status_code == 429
    assert blocked_other_ip.json()["error"]["code"] == "auth_rate_limited"
    assert blocked_other_ip.headers["retry-after"] == "60"

    second = World()
    same_ip = second.client("shared-client")
    for i in range(10):
        attempt = same_ip.post(BASE + "/login", json={"username": f"unknown{i}", "password": "wrong"}, headers=CSRF)
        assert attempt.status_code == 401
    blocked_ip = same_ip.post(BASE + "/login", json={"username": "otheruser", "password": "wrong"}, headers=CSRF)
    assert blocked_ip.status_code == 429 and blocked_ip.headers["retry-after"] == "60"


def test_login_rehashes_weak_hash():
    world = World(weak_hash=True)
    response = world.login(world.client())
    assert response.status_code == 200
    updated = asyncio.run(world.uow.users.get(world.user.tenant_id, world.user.id))
    assert updated.password_hash == "$argon2id$test$strong"


def test_refresh_rotates_and_reuse_revokes_the_family(caplog):
    world = World()
    client = world.client()
    login = world.login(client)
    first_cookie = _cookie(login)
    access = login.json()["access_token"]
    caplog.set_level(logging.INFO)
    rotated = client.post(BASE + "/refresh", headers=CSRF)
    assert rotated.status_code == 200
    assert rotated.headers["cache-control"] == "no-store"
    second_cookie = _cookie(rotated)
    assert second_cookie != first_cookie
    reused = client.post(BASE + "/refresh", headers={**CSRF, "Cookie": f"{_COOKIE}={first_cookie}"})
    assert reused.status_code == 401
    assert "auth refresh_reuse family=" in caplog.text
    assert any(record.levelno == logging.WARNING and "refresh_reuse" in record.message for record in caplog.records)
    latest = client.post(BASE + "/refresh", headers={**CSRF, "Cookie": f"{_COOKIE}={second_cookie}"})
    assert latest.status_code == 401
    me = client.get(BASE + "/me", headers={"Authorization": "Bearer " + access})
    assert me.status_code == 401


def test_refresh_expired_or_disabled_rows_are_revoked_without_being_used():
    for disabled in (False, True):
        world = World()
        client = world.client()
        login = world.login(client)
        raw = _cookie(login)
        if disabled:
            asyncio.run(world.uow.users.set_disabled(world.user.tenant_id, world.user.id, True))
        else:
            world.now += timedelta(hours=12)
        response = client.post(BASE + "/refresh", headers={**CSRF, "Cookie": f"{_COOKIE}={raw}"})
        assert response.status_code == 401
        rows = tuple(world.uow.refresh_tokens._rows.values())
        assert len(rows) == 1 and rows[0].used_at is None and rows[0].revoked_at is not None


class FailingRefreshRepository:
    def __init__(self) -> None:
        from rag_foundry_domain.users_testing import InMemoryRefreshTokenRepository

        self.inner = InMemoryRefreshTokenRepository()
        self.fail_create = False

    def __getattr__(self, name):
        return getattr(self.inner, name)

    async def create(self, token):
        if self.fail_create:
            raise RuntimeError("injected refresh create failure")
        return await self.inner.create(token)


def test_refresh_create_failure_rolls_back_mark_used():
    repo = FailingRefreshRepository()
    factory = InMemoryUnitOfWorkFactory(refresh_tokens=repo)
    world = World(factory=factory)
    client = world.client(raise_server_exceptions=False)
    login = world.login(client)
    old_cookie = _cookie(login)
    repo.fail_create = True
    failed = client.post(BASE + "/refresh", headers={**CSRF, "Cookie": f"{_COOKIE}={old_cookie}"})
    assert failed.status_code == 500
    repo.fail_create = False
    retried = client.post(BASE + "/refresh", headers={**CSRF, "Cookie": f"{_COOKIE}={old_cookie}"})
    assert retried.status_code == 200


def test_logout_clears_cookie_and_revokes_access_and_refresh():
    world = World()
    client = world.client()
    login = world.login(client)
    raw = _cookie(login)
    access = login.json()["access_token"]
    logged_out = client.post(BASE + "/logout", headers=CSRF)
    assert logged_out.status_code == 204
    clear = logged_out.headers["set-cookie"]
    assert "Max-Age=0" in clear and "Path=/api/v1/auth" in clear
    assert "HttpOnly" in clear and "Secure" in clear and "SameSite=Strict" in clear
    refreshed = client.post(BASE + "/refresh", headers={**CSRF, "Cookie": f"{_COOKIE}={raw}"})
    assert refreshed.status_code == 401
    me = client.get(BASE + "/me", headers={"Authorization": "Bearer " + access})
    assert me.status_code == 401


def test_csrf_fails_before_any_uow_is_opened():
    world = World()
    client = world.client()
    calls = (
        ("POST", "/login", {"username": "alice", "password": PASSWORD}),
        ("POST", "/refresh", None),
        ("POST", "/logout", None),
    )
    for method, path, body in calls:
        response = client.request(method, BASE + path, json=body)
        assert response.status_code == 403 and response.json()["error"]["code"] == "csrf_required"
        assert world.uow.opened == 0


def test_dev_and_unconfigured_modes_fail_closed():
    for settings, expected_status, expected_code in (
        (Settings(environment="test", auth_mode="dev", jwt_secret=SecretStr(SECRET)), 409, "login_dev_mode"),
        (Settings(environment="test", auth_mode="tokens"), 503, "login_not_configured"),
    ):
        app = create_app(settings)
        client = TestClient(app, base_url="https://testserver")
        response = client.post(
            BASE + "/login",
            json={"username": "alice", "password": PASSWORD},
            headers=CSRF,
        )
        assert response.status_code == expected_status
        assert response.json()["error"]["code"] == expected_code


def test_auth_logs_do_not_include_credentials(caplog):
    world = World()
    client = world.client()
    caplog.set_level(logging.DEBUG)
    response = world.login(client)
    cookie = _cookie(response)
    access = response.json()["access_token"]
    client.post(BASE + "/login", json={"username": "alice", "password": PASSWORD + "wrong"}, headers=CSRF)
    rotated = client.post(BASE + "/refresh", headers=CSRF)
    assert rotated.status_code == 200
    rotated_cookie = _cookie(rotated)
    new_access = rotated.json()["access_token"]
    reused = client.post(BASE + "/refresh", headers={**CSRF, "Cookie": f"{_COOKIE}={cookie}"})
    assert reused.status_code == 401
    client.post(BASE + "/logout", headers=CSRF)
    for secret in (PASSWORD, cookie, access, rotated_cookie, new_access):
        assert secret not in caplog.text


class LostRaceRepository:
    def __init__(self) -> None:
        from rag_foundry_domain.users_testing import InMemoryRefreshTokenRepository

        self.inner = InMemoryRefreshTokenRepository()

    def __getattr__(self, name):
        return getattr(self.inner, name)

    async def mark_used(self, tenant_id, token_id, now):
        return False


def test_refresh_lost_mark_used_race_is_logged_as_real_reuse(caplog):
    repo = LostRaceRepository()
    world = World(factory=InMemoryUnitOfWorkFactory(refresh_tokens=repo))
    client = world.client()
    raw = _cookie(world.login(client))
    caplog.set_level(logging.INFO)
    response = client.post(BASE + "/refresh", headers={**CSRF, "Cookie": f"{_COOKIE}={raw}"})
    assert response.status_code == 401
    assert "Max-Age=0" in response.headers["set-cookie"]
    rows = tuple(repo.inner._rows.values())
    assert len(rows) == 1 and rows[0].revoked_at is not None
    assert any(r.levelno == logging.WARNING and "refresh_reuse" in r.message for r in caplog.records)

