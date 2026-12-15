"""Real-authentication isolation (ADR-0030): no auth override, tokens minted at runtime, in-memory UoW.

Scope comes from the token row only. Services are overridden or trapped; authentication is the real chain.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from rag_foundry_api import deps
from rag_foundry_api.auth_rate_limit import FailedAuthLimiter
from rag_foundry_api.main import create_app
from rag_foundry_api.tokens import TOKEN_RE, TokenAuthenticator, new_token
from rag_foundry_core.settings import Settings
from rag_foundry_domain.auth import ApiToken
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.testing import InMemoryDocumentRepository
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_ingestion.intake import IntakeService
from rag_foundry_storage.local_store import LocalObjectStore

from tests.security.test_tenant_routes import OPENAPI, TRAPPED, _strip, _Trap

TENANT, OTHER_TENANT = str(uuid.uuid4()), str(uuid.uuid4())
PROJ_A, PROJ_B, PROJ_C = (str(uuid.uuid4()) for _ in range(3))
ADMIN_BASE = "/api/v1/admin/tokens"
PUBLIC_AUTH_ROUTES = {
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/auth/logout"),
}


class World:
    """Four runtime-minted credentials over one in-memory UoW."""

    def __init__(self) -> None:
        self.uow = InMemoryUnitOfWorkFactory()
        self.raw: dict[str, str] = {}
        self.rows: dict[str, ApiToken] = {}
        self.mint("A", TENANT, (PROJ_A,), "admin")
        self.mint("A2", TENANT, (PROJ_B,), "admin")
        self.mint("B", TENANT, (PROJ_B,), "member")
        self.mint("C", OTHER_TENANT, (PROJ_C,), "admin")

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
        self.rows[name] = row

    def headers(self, name) -> dict[str, str]:
        return {"Authorization": "Bearer " + self.raw[name]}

    def app(self, settings=None):
        app = create_app(settings or Settings(environment="test", auth_mode="tokens"))
        app.dependency_overrides[deps.get_container] = lambda: None
        app.dependency_overrides[deps.get_uow] = lambda: self.uow
        app.state.authenticators = (TokenAuthenticator(self.uow),)
        app.state.auth_limiter = FailedAuthLimiter(ip_limit=10_000, prefix_limit=10_000)
        return app

    def is_revoked(self, name) -> bool:
        row = asyncio.run(self.uow.tokens.get(self.rows[name].tenant_id, self.rows[name].id))
        return row.revoked_at is not None


def _world_client():
    world = World()
    return world, TestClient(world.app())


def test_me_reflects_token_scope_only():
    world, client = _world_client()
    response = client.get("/api/v1/auth/me", headers=world.headers("A"))
    assert response.status_code == 200
    assert response.json() == {
        "actor_id": "actor-a",
        "tenant_id": TENANT,
        "project_ids": [PROJ_A],
        "mode": "token",
        "roles": ["admin"],
        "display_name": None,
        "must_change_password": False,
    }
    for raw in world.raw.values():
        assert raw not in response.text
    other = client.get("/api/v1/auth/me", headers=world.headers("C")).json()
    assert other["tenant_id"] == OTHER_TENANT and other["project_ids"] == [PROJ_C]
    assert PROJ_A not in json.dumps(other) and PROJ_B not in json.dumps(other)


def test_token_for_other_project_is_identical_404():
    world = World()
    app = world.app()
    for dep in TRAPPED:
        if dep is not deps.get_uow:
            app.dependency_overrides[dep] = lambda: _Trap()
    client = TestClient(app)
    headers = world.headers("A")
    unknown = str(uuid.uuid4())
    rid, aid = str(uuid.uuid4()), str(uuid.uuid4())
    decision = {"decision": "approve", "args_sha256": "a" * 64}

    def calls(project):
        base = f"/api/v1/projects/{project}"
        return (
            client.get(f"{base}/approvals", headers=headers),
            client.post(f"{base}/approvals/{aid}/decision", json=decision, headers=headers),
            client.get(f"{base}/runs/{rid}/events", headers=headers),
        )

    for foreign, missing in zip(calls(PROJ_B), calls(unknown), strict=True):
        assert foreign.status_code == missing.status_code == 404
        assert _strip(foreign) == _strip(missing)


def test_other_project_version_id_is_identical_404(tmp_path):
    world = World()
    victim = Scope(tenant_id=TENANT, project_id=PROJ_B)
    service = IntakeService(
        LocalObjectStore(tmp_path / "objects"),
        InMemoryUnitOfWorkFactory(documents=InMemoryDocumentRepository([victim])),
        max_bytes=1000,
    )

    async def chunks():
        yield b"hello"

    outcome = asyncio.run(service.ingest(victim, chunks(), media_type="text/plain", filename="a.txt"))
    app = world.app()
    app.dependency_overrides[deps.get_intake_service] = lambda: service
    client = TestClient(app)
    base = "/api/v1/documents/{}/versions/{}"
    seeded = client.get(base.format(outcome.document.id, outcome.version.id), headers=world.headers("A"))
    unknown = client.get(base.format(uuid.uuid4(), uuid.uuid4()), headers=world.headers("A"))
    assert seeded.status_code == unknown.status_code == 404
    assert _strip(seeded) == _strip(unknown)


def test_no_or_bad_token_is_401_on_every_route():
    world = World()
    app = world.app()
    for dep in TRAPPED:
        app.dependency_overrides[dep] = lambda: _Trap()
    client = TestClient(app)
    well_formed_unknown = "Bearer ragf_aaaaaaaa_" + "A" * 43
    variants = (
        {},
        {"Authorization": "Bearer " + "x" * 20},
        {"Authorization": "Basic abc"},
        {"Authorization": well_formed_unknown},
    )
    paths = json.loads(OPENAPI.read_text(encoding="utf-8"))["paths"]
    checked = 0
    for path, operations in paths.items():
        if path == "/health":
            continue
        url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
        for method in operations:
            if (method.upper(), path) in PUBLIC_AUTH_ROUTES:
                continue
            for headers in variants:
                response = client.request(method.upper(), url, headers=headers)
                assert response.status_code == 401, (method, path, headers, response.status_code)
                assert response.headers.get("www-authenticate") == "Bearer", (method, path)
                checked += 1
    assert checked >= 4 * 40


def test_public_auth_routes_need_csrf_header():
    world = World()
    client = TestClient(world.app())
    calls = (
        ("POST", "/api/v1/auth/login", {"username": "alice", "password": "correct horse battery"}),
        ("POST", "/api/v1/auth/refresh", None),
        ("POST", "/api/v1/auth/logout", None),
    )
    for method, path, body in calls:
        response = client.request(method, path, json=body)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "csrf_required"


def test_admins_on_different_projects_cannot_see_or_revoke_each_other():
    world, client = _world_client()

    def listed(name):
        response = client.get(ADMIN_BASE, headers=world.headers(name))
        assert response.status_code == 200
        for raw in world.raw.values():
            assert raw not in response.text
        for entry in response.json():
            assert "token" not in entry and "sha256" not in entry
        return {entry["id"] for entry in response.json()}

    assert listed("A") == {world.rows["A"].id}
    assert listed("A2") == {world.rows["A2"].id, world.rows["B"].id}
    assert listed("C") == {world.rows["C"].id}

    def revoke(caller, target):
        return client.post(f"{ADMIN_BASE}/{world.rows[target].id}/revoke", headers=world.headers(caller))

    unknown = client.post(f"{ADMIN_BASE}/{uuid.uuid4()}/revoke", headers=world.headers("A"))
    assert unknown.status_code == 404
    for caller, target in (("A", "A2"), ("A", "B"), ("A2", "A"), ("C", "A"), ("C", "A2")):
        response = revoke(caller, target)
        assert response.status_code == 404, (caller, target)
        assert _strip(response) == _strip(unknown)
    assert not any(world.is_revoked(name) for name in ("A", "A2", "B", "C"))
    assert revoke("A2", "B").status_code == 200
    assert world.is_revoked("B")


def test_admin_cannot_grant_foreign_project_and_member_is_not_admin():
    world, client = _world_client()
    body = {"actor_id": "new-actor", "role": "member", "project_ids": [PROJ_B], "days": 10}
    refused = client.post(ADMIN_BASE, json=body, headers=world.headers("A"))
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "admin_scope"
    mixed = client.post(ADMIN_BASE, json={**body, "project_ids": [PROJ_A, PROJ_B]}, headers=world.headers("A"))
    assert mixed.status_code == 403 and mixed.json()["error"]["code"] == "admin_scope"
    for response in (
        client.post(ADMIN_BASE, json=body, headers=world.headers("B")),
        client.get(ADMIN_BASE, headers=world.headers("B")),
        client.post(f"{ADMIN_BASE}/{world.rows['A2'].id}/revoke", headers=world.headers("B")),
    ):
        assert response.status_code == 403 and response.json()["error"]["code"] == "admin_required"
    assert len(asyncio.run(world.uow.tokens.list(TENANT))) == 3


def test_created_token_is_shown_once_with_no_store_and_audited():
    world, client = _world_client()
    body = {"actor_id": "new-actor", "role": "member", "project_ids": [PROJ_A], "days": 7}
    created = client.post(ADMIN_BASE, json=body, headers=world.headers("A"))
    assert created.status_code == 201
    assert created.headers["cache-control"] == "no-store"
    data = created.json()
    assert TOKEN_RE.fullmatch(data["token"])
    assert data["created_by"] == "actor-a" and data["role"] == "member" and data["project_ids"] == [PROJ_A]
    assert "sha256" not in data
    # The new credential works on the next request, and the list never repeats it.
    me = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + data["token"]})
    assert me.status_code == 200 and me.json()["actor_id"] == "new-actor"
    assert data["token"] not in client.get(ADMIN_BASE, headers=world.headers("A")).text
    audit = asyncio.run(world.uow.auth_audit.list(TENANT))
    assert [(e.action, e.token_id, e.actor) for e in audit] == [("token_created", data["id"], "actor-a")]
    for days in (0, 366):
        bad = client.post(ADMIN_BASE, json={**body, "days": days}, headers=world.headers("A"))
        assert bad.status_code == 422
    reserved = client.post(ADMIN_BASE, json={**body, "actor_id": "local-dev"}, headers=world.headers("A"))
    assert reserved.status_code == 422
    client.post(f"{ADMIN_BASE}/{data['id']}/revoke", headers=world.headers("A"))
    again = client.post(f"{ADMIN_BASE}/{data['id']}/revoke", headers=world.headers("A"))
    assert again.status_code == 200 and again.json()["revoked_at"] is not None
    actions = [e.action for e in asyncio.run(world.uow.auth_audit.list(TENANT))]
    assert actions.count("token_revoked") == 1


def test_dev_mode_cannot_mint_tokens():
    world = World()
    app = world.app(Settings(environment="test", auth_mode="dev"))
    client = TestClient(app)
    body = {"actor_id": "new-actor", "role": "admin", "project_ids": [str(uuid.uuid4())], "days": 5}
    response = client.post(ADMIN_BASE, json=body)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "admin_tokens_dev_mode"
    assert len(asyncio.run(world.uow.tokens.list(TENANT))) == 3
    assert asyncio.run(world.uow.auth_audit.list(TENANT)) == []


def test_revoked_token_fails_next_request():
    world, client = _world_client()
    assert client.get("/api/v1/auth/me", headers=world.headers("A")).status_code == 200
    revoked = client.post(f"{ADMIN_BASE}/{world.rows['A'].id}/revoke", headers=world.headers("A"))
    assert revoked.status_code == 200  # a self-revoke is allowed
    after = client.get("/api/v1/auth/me", headers=world.headers("A"))
    assert after.status_code == 401
    assert after.headers["www-authenticate"] == "Bearer"
