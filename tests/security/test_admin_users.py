"""Admin users API (ADR-0033 D1, D9): real authentication, in-memory UoW, tokens and sessions together."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from pydantic import SecretStr
from rag_foundry_api import deps
from rag_foundry_api.auth_rate_limit import FailedAuthLimiter
from rag_foundry_api.passwords import PasswordService
from rag_foundry_api.sessions import JwtSessionAuthenticator
from rag_foundry_api.tokens import TokenAuthenticator, new_token
from rag_foundry_core.settings import Settings
from rag_foundry_domain.auth import ApiToken
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

from tests.security.test_change_password import MapHasher
from tests.security.test_login import CSRF, SECRET
from tests.security.test_tenant_routes import _strip

TENANT, OTHER_TENANT = str(uuid.uuid4()), str(uuid.uuid4())
PROJ_A, PROJ_B, PROJ_U = (str(uuid.uuid4()) for _ in range(3))
BASE = "/api/v1/admin/users"
AUTH = "/api/v1/auth"
PASSWORD = "correct horse battery"


class World:
    def __init__(self) -> None:
        self.uow = InMemoryUnitOfWorkFactory()
        self.now = datetime.now(UTC)
        self.raw: dict[str, str] = {}
        self.mint("A", TENANT, (PROJ_A,), "admin")
        self.mint("A2", TENANT, (PROJ_B,), "admin")
        self.mint("X", OTHER_TENANT, (PROJ_U,), "admin")
        self.mint("M", TENANT, (PROJ_A,), "member")
        self.app = self._app(Settings(environment="test", auth_mode="tokens", jwt_secret=SecretStr(SECRET)))
        self.client = self.new_client()

    def _app(self, settings):
        from rag_foundry_api.main import create_app

        app = create_app(settings)
        app.dependency_overrides[deps.get_container] = lambda: None
        app.dependency_overrides[deps.get_uow] = lambda: self.uow
        app.dependency_overrides[deps.get_clock] = lambda: lambda: self.now
        app.state.password_service = PasswordService(MapHasher())
        app.state.login_limiter = FailedAuthLimiter()
        app.state.auth_limiter = FailedAuthLimiter(ip_limit=10_000, prefix_limit=10_000)
        app.state.authenticators = (
            TokenAuthenticator(self.uow),
            JwtSessionAuthenticator(self.uow, SECRET, "rag-foundry", "rag-foundry-api"),
        )
        return app

    def new_client(self) -> TestClient:
        return TestClient(self.app, base_url="https://testserver")

    def mint(self, name, tenant, projects, role) -> None:
        raw, public_id, sha256 = new_token()
        now = datetime.now(UTC)
        row = ApiToken(
            id=str(uuid.uuid4()),
            public_id=public_id,
            sha256=sha256,
            tenant_id=tenant,
            project_ids=projects,
            actor_id=f"actor-{name.lower()}",
            role=role,
            created_by="bootstrap",
            created_at=now,
            expires_at=now + timedelta(days=30),
        )
        asyncio.run(self.uow.tokens.create(row))
        self.raw[name] = raw

    def h(self, name) -> dict[str, str]:
        return {"Authorization": "Bearer " + self.raw[name]}

    def create(self, caller, username, projects, role="member", password=PASSWORD, name="Some User"):
        body = {"username": username, "display_name": name, "role": role, "project_ids": projects}
        if password is not None:
            body["password"] = password
        return self.client.post(BASE, json=body, headers=self.h(caller))

    def login(self, username, password=PASSWORD, client=None):
        return (client or self.new_client()).post(
            AUTH + "/login", json={"username": username, "password": password}, headers=CSRF
        )

    def user_row(self, user_id):
        return asyncio.run(self.uow.users.get(TENANT, user_id))

    def clear_must_change(self, user_id) -> None:
        row = self.user_row(user_id)
        self.uow.users._rows[user_id] = dataclasses.replace(row, must_change_password=False)  # type: ignore[attr-defined]

    def audit(self):
        return asyncio.run(self.uow.auth_audit.list(TENANT, 100))


def _routes(user_id):
    return (
        ("GET", BASE, None),
        ("POST", BASE, {"username": "newbie", "display_name": "N", "role": "member", "project_ids": [PROJ_A]}),
        ("PATCH", f"{BASE}/{user_id}", {"display_name": "Z"}),
        ("POST", f"{BASE}/{user_id}/reset-password", None),
        ("POST", f"{BASE}/{user_id}/disable", None),
        ("POST", f"{BASE}/{user_id}/enable", None),
    )


def test_member_gets_403_on_all_routes():
    world = World()
    for method, path, body in _routes(str(uuid.uuid4())):
        response = world.client.request(method, path, json=body, headers=world.h("M"))
        assert response.status_code == 403, (method, path)
        assert response.json()["error"]["code"] == "admin_required"


def test_admin_sees_and_edits_only_users_in_own_projects():
    world = World()
    carol = world.create("A", "carol", [PROJ_A]).json()["user"]
    bob = world.create("A2", "bob", [PROJ_B]).json()["user"]
    ids = lambda caller: {u["id"] for u in world.client.get(BASE, headers=world.h(caller)).json()}  # noqa: E731
    assert ids("A") == {carol["id"]}
    assert ids("A2") == {bob["id"]}
    assert ids("X") == set()
    for entry in world.client.get(BASE, headers=world.h("A")).json():
        assert "password_hash" not in entry and "password" not in entry

    unknown = world.client.post(f"{BASE}/{uuid.uuid4()}/disable", headers=world.h("A"))
    assert unknown.status_code == 404
    before = world.user_row(bob["id"])
    for caller in ("A", "X"):
        for method, suffix, body in (
            ("PATCH", "", {"display_name": "Hacked"}),
            ("POST", "/reset-password", None),
            ("POST", "/disable", None),
            ("POST", "/enable", None),
        ):
            response = world.client.request(method, f"{BASE}/{bob['id']}{suffix}", json=body, headers=world.h(caller))
            assert response.status_code == 404, (caller, method, suffix)
            assert _strip(response) == _strip(unknown)
    assert world.user_row(bob["id"]) == before
    malformed = world.client.patch(f"{BASE}/not-a-uuid", json={}, headers=world.h("A"))
    assert malformed.status_code == 404 and _strip(malformed) == _strip(unknown)

    patched = world.client.patch(f"{BASE}/{bob['id']}", json={"display_name": "Bobby"}, headers=world.h("A2"))
    assert patched.status_code == 200 and patched.json()["display_name"] == "Bobby"


def test_admin_cannot_grant_foreign_project_on_create_or_patch():
    world = World()
    refused = world.create("A", "dora", [PROJ_B])
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "admin_scope"
    mixed = world.create("A", "dora", [PROJ_A, PROJ_B])
    assert mixed.status_code == 403 and mixed.json()["error"]["code"] == "admin_scope"
    carol = world.create("A", "carol", [PROJ_A]).json()["user"]
    before = world.user_row(carol["id"])
    for body in ({"role": "admin", "project_ids": [PROJ_A, PROJ_B]}, {"project_ids": [PROJ_B]}):
        response = world.client.patch(f"{BASE}/{carol['id']}", json=body, headers=world.h("A"))
        assert response.status_code == 403 and response.json()["error"]["code"] == "admin_scope"
    assert world.user_row(carol["id"]) == before
    ok = world.client.patch(f"{BASE}/{carol['id']}", json={"role": "admin"}, headers=world.h("A"))
    assert ok.status_code == 200 and ok.json()["role"] == "admin" and ok.json()["project_ids"] == [PROJ_A]


def test_create_without_password_shows_temporary_once_and_gates_the_session():
    world = World()
    response = world.create("A", "carol", [PROJ_A], password=None)
    assert response.status_code == 201 and response.headers["cache-control"] == "no-store"
    body = response.json()
    temporary = body["temporary_password"]
    assert temporary and body["user"]["must_change_password"] is True
    assert "password" not in body["user"]
    listed = world.client.get(BASE, headers=world.h("A"))
    assert temporary not in listed.text
    login = world.login("carol", temporary)
    assert login.status_code == 200 and login.json()["must_change_password"] is True
    gated = world.client.get(
        f"/api/v1/projects/{PROJ_A}/documents", headers={"Authorization": "Bearer " + login.json()["access_token"]}
    )
    assert gated.status_code == 403 and gated.json()["error"]["code"] == "password_change_required"


def test_create_with_password_checks_policy_and_still_requires_change():
    world = World()
    weak = world.create("A", "carol", [PROJ_A], password="short")
    assert weak.status_code == 422 and weak.json()["error"]["code"] == "password_policy"
    assert weak.json()["error"]["detail"] == {"reason": "too_short"} and "short" not in weak.json()["error"]["message"]
    ok = world.create("A", "carol", [PROJ_A])
    assert ok.status_code == 201 and ok.json()["temporary_password"] is None
    assert ok.json()["user"]["must_change_password"] is True
    assert PASSWORD not in ok.text
    assert world.login("carol").status_code == 200
    audit = [e for e in world.audit() if e.action == "user_created"]
    assert len(audit) == 1 and audit[0].user_id == ok.json()["user"]["id"] and audit[0].actor == "actor-a"


def test_username_and_token_actor_never_collide_in_a_tenant():
    world = World()
    clash = world.create("A", "actor-a", [PROJ_A])
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "username_taken"
    assert world.create("A", "carol", [PROJ_A]).status_code == 201
    duplicate = world.create("A", "CAROL", [PROJ_A])
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "username_taken"
    across = world.create("X", "carol", [PROJ_U])
    assert across.status_code == 409 and across.json()["error"]["code"] == "username_taken"

    token_body = {"actor_id": "carol", "role": "member", "project_ids": [PROJ_A], "days": 5}
    taken = world.client.post("/api/v1/admin/tokens", json=token_body, headers=world.h("A"))
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "actor_taken"
    other = world.client.post(
        "/api/v1/admin/tokens", json={**token_body, "project_ids": [PROJ_U]}, headers=world.h("X")
    )
    assert other.status_code == 201


def test_reset_password_revokes_sessions_and_writes_audit():
    world = World()
    carol = world.create("A", "carol", [PROJ_A]).json()["user"]
    old_client = world.new_client()
    old_login = world.login("carol", client=old_client)
    assert old_login.status_code == 200
    old_headers = {"Authorization": "Bearer " + old_login.json()["access_token"]}
    assert old_client.get(AUTH + "/me", headers=old_headers).status_code == 200
    world.now += timedelta(seconds=5)
    reset = world.client.post(f"{BASE}/{carol['id']}/reset-password", headers=world.h("A"))
    assert reset.status_code == 200 and reset.headers["cache-control"] == "no-store"
    temporary = reset.json()["temporary_password"]
    assert set(reset.json()) == {"temporary_password"}
    assert world.login("carol").status_code == 401
    assert old_client.post(AUTH + "/refresh", headers=CSRF).status_code == 401
    assert old_client.get(AUTH + "/me", headers=old_headers).status_code == 401
    fresh = world.login("carol", temporary)
    assert fresh.status_code == 200 and fresh.json()["must_change_password"] is True
    assert world.user_row(carol["id"]).password_changed_at.microsecond == 0
    assert any(e.action == "password_reset" and e.user_id == carol["id"] for e in world.audit())


def test_disable_blocks_access_at_once_and_enable_restores_login():
    world = World()
    carol = world.create("A", "carol", [PROJ_A]).json()["user"]
    client = world.new_client()
    access = world.login("carol", client=client).json()["access_token"]
    headers = {"Authorization": "Bearer " + access}
    assert client.get(AUTH + "/me", headers=headers).status_code == 200
    disabled = world.client.post(f"{BASE}/{carol['id']}/disable", headers=world.h("A"))
    assert disabled.status_code == 200 and disabled.json()["disabled"] is True
    assert client.get(AUTH + "/me", headers=headers).status_code == 401
    assert world.login("carol").status_code == 401
    again = world.client.post(f"{BASE}/{carol['id']}/disable", headers=world.h("A"))
    assert again.status_code == 200
    enabled = world.client.post(f"{BASE}/{carol['id']}/enable", headers=world.h("A"))
    assert enabled.status_code == 200 and enabled.json()["disabled"] is False
    assert world.client.post(f"{BASE}/{carol['id']}/enable", headers=world.h("A")).status_code == 200
    assert world.login("carol").status_code == 200
    actions = [e.action for e in world.audit() if e.user_id == carol["id"]]
    assert actions.count("user_disabled") == 1 and actions.count("user_enabled") == 1


def test_admin_cannot_change_own_role_or_disable_self():
    world = World()
    dave = world.create("A", "dave", [PROJ_A], role="admin").json()["user"]
    world.clear_must_change(dave["id"])
    login = world.login("dave")
    headers = {"Authorization": "Bearer " + login.json()["access_token"]}
    role = world.client.patch(f"{BASE}/{dave['id']}", json={"role": "member"}, headers=headers)
    assert role.status_code == 409 and role.json()["error"]["code"] == "admin_self_change"
    disable = world.client.post(f"{BASE}/{dave['id']}/disable", headers=headers)
    assert disable.status_code == 409 and disable.json()["error"]["code"] == "admin_self_change"
    renamed = world.client.patch(f"{BASE}/{dave['id']}", json={"display_name": "Dave D"}, headers=headers)
    assert renamed.status_code == 200
    assert world.user_row(dave["id"]).disabled is False and world.user_row(dave["id"]).role == "admin"
    before = world.user_row(dave["id"])
    reset = world.client.post(f"{BASE}/{dave['id']}/reset-password", headers=headers)
    assert reset.status_code == 409 and reset.json()["error"]["code"] == "admin_self_change"
    assert "temporary_password" not in reset.text
    assert world.user_row(dave["id"]) == before
    assert world.client.get(AUTH + "/me", headers=headers).status_code == 200


def test_dev_mode_refuses_writes():
    world = World()
    app = world._app(Settings(environment="test", auth_mode="dev"))
    client = TestClient(app)
    body = {"username": "carol", "display_name": "C", "role": "member", "project_ids": [PROJ_A]}
    assert client.post(BASE, json=body).json()["error"]["code"] == "admin_users_dev_mode"
    for suffix in ("/reset-password", "/disable", "/enable"):
        response = client.post(f"{BASE}/{uuid.uuid4()}{suffix}")
        assert response.status_code == 409 and response.json()["error"]["code"] == "admin_users_dev_mode"
    patched = client.patch(f"{BASE}/{uuid.uuid4()}", json={})
    assert patched.status_code == 409 and patched.json()["error"]["code"] == "admin_users_dev_mode"


def test_no_response_or_log_carries_a_hash_or_password(caplog):
    world = World()
    caplog.set_level(logging.DEBUG)
    created = world.create("A", "carol", [PROJ_A], password=None)
    carol = created.json()["user"]
    reset = world.client.post(f"{BASE}/{carol['id']}/reset-password", headers=world.h("A"))
    responses = [
        created,
        reset,
        world.create("A", "erin", [PROJ_A]),
        world.client.get(BASE, headers=world.h("A")),
        world.client.patch(f"{BASE}/{carol['id']}", json={"display_name": "C2"}, headers=world.h("A")),
        world.client.post(f"{BASE}/{carol['id']}/disable", headers=world.h("A")),
        world.client.post(f"{BASE}/{carol['id']}/enable", headers=world.h("A")),
    ]
    for response in responses:
        assert "$argon2id$" not in response.text
    secrets = (created.json()["temporary_password"], reset.json()["temporary_password"], PASSWORD)
    for secret in secrets:
        assert secret not in caplog.text
        assert all(secret not in repr(entry) for entry in world.audit())
    assert "$argon2id$" not in caplog.text
