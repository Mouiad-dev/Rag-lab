from __future__ import annotations

import asyncio
import dataclasses
import logging
from datetime import timedelta

from rag_foundry_api.passwords import PasswordService
from rag_foundry_api.tokens import TokenAuthenticator, new_token
from rag_foundry_domain.auth import ApiToken
from rag_foundry_domain.documents import new_id

from tests.security.test_login import BASE, CSRF, NOW, PASSWORD, World, _cookie

NEW_PASSWORD = "a brand new passphrase"


class MapHasher:
    """Stores the password in the fake hash, so a changed password really changes what verifies."""

    def hash(self, password: str) -> str:
        return "$argon2id$map$" + password

    def verify(self, stored_hash: str, password: str) -> bool:
        return stored_hash == "$argon2id$map$" + password

    def check_needs_rehash(self, stored_hash: str) -> bool:
        return False


class ChangeWorld(World):
    """A World with a mapping hasher whose single user can be flagged must_change_password."""

    def __init__(self, *, must_change: bool = False) -> None:
        super().__init__()
        self.passwords = PasswordService(MapHasher())
        self.app.state.password_service = self.passwords
        changed = dataclasses.replace(
            self.user, password_hash=self.passwords.hash(PASSWORD), must_change_password=must_change
        )
        self.uow.users._rows[changed.id] = changed  # type: ignore[attr-defined]
        self.user = changed


def _auth(access: str) -> dict[str, str]:
    return {"Authorization": "Bearer " + access}


def _change(client, access: str, current: str = PASSWORD, new: str = NEW_PASSWORD, headers=None):
    return client.post(
        BASE + "/password",
        json={"current_password": current, "new_password": new},
        headers={**_auth(access), **(CSRF if headers is None else headers)},
    )


def test_change_password_ok_revokes_other_families_and_keeps_current():
    world = ChangeWorld()
    client = world.client()
    other = world.client()
    other_login = world.login(other)
    other_cookie = _cookie(other_login)
    login = world.login(client)
    current_cookie = _cookie(login)
    world.now += timedelta(seconds=5)
    response = _change(client, login.json()["access_token"])
    assert response.status_code == 204
    stored = asyncio.run(world.uow.users.get(world.user.tenant_id, world.user.id))
    assert stored.must_change_password is False and stored.password_changed_at.microsecond == 0

    assert world.login(world.client()).status_code == 401
    assert world.login(world.client(), password=NEW_PASSWORD).status_code == 200
    revoked = other.post(BASE + "/refresh", headers={**CSRF, "Cookie": f"ragf_refresh={other_cookie}"})
    assert revoked.status_code == 401

    world.now += timedelta(seconds=2)
    kept = client.post(BASE + "/refresh", headers={**CSRF, "Cookie": f"ragf_refresh={current_cookie}"})
    assert kept.status_code == 200
    me = client.get(BASE + "/me", headers=_auth(kept.json()["access_token"]))
    assert me.status_code == 200


def test_old_access_token_is_rejected_after_the_change():
    world = ChangeWorld()
    client = world.client()
    older = world.login(world.client())  # another session, issued earlier
    world.now += timedelta(seconds=2)
    current = world.login(client)
    world.now += timedelta(seconds=2)
    assert _change(client, current.json()["access_token"]).status_code == 204
    me = client.get(BASE + "/me", headers=_auth(older.json()["access_token"]))
    assert me.status_code == 401


def test_wrong_current_password_is_limited():
    world = ChangeWorld()
    client = world.client()
    access = world.login(client).json()["access_token"]
    for _ in range(5):
        response = _change(client, access, current="not the password")
        assert response.status_code == 401 and response.json()["error"]["code"] == "password_wrong"
    blocked = _change(client, access, current="not the password")
    assert blocked.status_code == 429 and blocked.json()["error"]["code"] == "auth_rate_limited"


def test_policy_reasons_are_returned_without_echoing_passwords():
    world = ChangeWorld()
    client = world.client()
    access = world.login(client).json()["access_token"]
    cases = (
        ("short one", "too_short"),
        ("my alice secret phrase", "contains_username"),
        (PASSWORD, "same_as_old"),
    )
    for new, reason in cases:
        response = _change(client, access, new=new)
        body = response.json()
        assert response.status_code == 422
        assert body["error"]["code"] == "password_policy" and body["error"]["detail"] == {"reason": reason}
        assert new not in response.text


def test_real_api_token_caller_gets_409():
    world = ChangeWorld()
    client = world.client()
    raw, public_id, sha256 = new_token()
    row = ApiToken(
        id=new_id(),
        public_id=public_id,
        sha256=sha256,
        tenant_id=world.user.tenant_id,
        project_ids=world.user.project_ids,
        actor_id="svc-actor",
        role="member",
        created_by="bootstrap",
        created_at=NOW,
        expires_at=NOW + timedelta(days=30),
    )
    asyncio.run(world.uow.tokens.create(row))
    world.app.state.authenticators = (TokenAuthenticator(world.uow), *world.app.state.authenticators)
    response = _change(client, raw)
    assert raw.startswith("ragf_")
    assert response.status_code == 409 and response.json()["error"]["code"] == "password_change_session_only"


def test_must_change_gate_and_release_after_change():
    world = ChangeWorld(must_change=True)
    client = world.client()
    login = world.login(client)
    assert login.json()["must_change_password"] is True
    access = login.json()["access_token"]
    docs = f"/api/v1/projects/{world.user.project_ids[0]}/documents"
    blocked = client.get(docs, headers=_auth(access))
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "password_change_required"
    assert client.get(BASE + "/me", headers=_auth(access)).status_code == 200

    world.now += timedelta(seconds=2)
    assert _change(client, access).status_code == 204
    world.now += timedelta(seconds=2)
    refreshed = client.post(BASE + "/refresh", headers=CSRF)
    assert refreshed.status_code == 200 and refreshed.json()["must_change_password"] is False
    allowed = client.get(docs, headers=_auth(refreshed.json()["access_token"]))
    # The test World has no container (get_container is None), so the route passes the gate and then answers 503.
    assert allowed.status_code == 503


def test_gate_blocks_other_auth_routes_and_logout_still_works():
    world = ChangeWorld(must_change=True)
    client = world.client()
    access = world.login(client).json()["access_token"]
    blocked = client.get("/api/v1/admin/tokens", headers=_auth(access))
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "password_change_required"
    # Logout has no Auth dependency (it works from the cookie), so the gate does not apply to it.
    assert client.post(BASE + "/logout", headers=CSRF).status_code == 204
    assert client.post(BASE + "/refresh", headers=CSRF).status_code == 401


def test_missing_csrf_header_is_forbidden():
    world = ChangeWorld()
    client = world.client()
    access = world.login(client).json()["access_token"]
    response = _change(client, access, headers={})
    assert response.status_code == 403 and response.json()["error"]["code"] == "csrf_required"


def test_logs_contain_no_password(caplog):
    world = ChangeWorld()
    client = world.client()
    access = world.login(client).json()["access_token"]
    caplog.set_level(logging.DEBUG)
    _change(client, access, current="wrong current value")
    _change(client, access, new="short")
    assert _change(client, access).status_code == 204
    for secret in ("wrong current value", NEW_PASSWORD, PASSWORD, access):
        assert secret not in caplog.text
    assert "auth password_changed user=" in caplog.text
