"""Free, code-only provider endpoint connection tests."""

from __future__ import annotations

import base64
import logging
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr
from rag_foundry_api import deps
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.credentials import get_probe_transport
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.credentials import CredentialService
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_storage.secret_cipher import AesGcmSecretCipher

BASE = "/api/v1/admin/provider-endpoints"
STORE_KEY = "stored-provider-key-48a7"
BODY_KEY = "body-provider-key-991c"
ENV_KEY = "environment-provider-key-60fa"


class World:
    def __init__(self):
        self.tenant = str(uuid.uuid4())
        self.uow = InMemoryUnitOfWorkFactory()
        self.now = datetime.now(UTC).replace(microsecond=0)
        secret = base64.urlsafe_b64encode(__import__("secrets").token_bytes(32)).decode().rstrip("=")
        cipher = AesGcmSecretCipher.from_settings(Settings(environment="test", secrets_key=SecretStr(secret)))
        endpoints = [
            SimpleNamespace(
                id="anthropic-main",
                adapter="anthropic",
                local=False,
                base_url="https://api.example.test",
                api_key_env="TEST_PROVIDER_KEY",
            ),
            SimpleNamespace(
                id="ollama-local",
                adapter="ollama",
                local=True,
                base_url="http://localhost:11434",
                api_key_env=None,
            ),
        ]
        self.container = SimpleNamespace(
            providers_file="loaded",
            providers_config=SimpleNamespace(endpoints=endpoints),
            credentials=CredentialService(cipher),
        )
        self.app = create_app(Settings(environment="test"))
        self.app.dependency_overrides[deps.get_uow] = lambda: self.uow
        self.app.dependency_overrides[deps.get_container] = lambda: self.container
        self.app.dependency_overrides[deps.get_clock] = lambda: lambda: self.now
        self.app.dependency_overrides[get_auth_context] = lambda: AuthContext(
            self.tenant, ("project-a",), "admin-a", roles=frozenset({"admin"})
        )
        self.client = TestClient(self.app)

    def probe(self, *, status=200, inspect=None):
        def handler(request):
            if inspect:
                inspect(request)
            return httpx.Response(status, stream=httpx.ByteStream(b""))

        self.app.dependency_overrides[get_probe_transport] = lambda: httpx.MockTransport(handler)

    def test(self, endpoint="anthropic-main", body=None):
        return self.client.post(f"{BASE}/{endpoint}/test", json=body)

    def create(self, key=STORE_KEY):
        return self.client.post(
            "/api/v1/admin/credentials",
            json={"endpoint_id": "anthropic-main", "name": "Primary", "api_key": key},
        ).json()


def test_admin_only_and_unknown_endpoint():
    world = World()
    world.app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        world.tenant, ("project-a",), "member-a", roles=frozenset({"member"})
    )
    assert world.test().status_code == 403
    world.app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        world.tenant, ("project-a",), "admin-a", roles=frozenset({"admin"})
    )
    response = world.test("unknown")
    assert response.status_code == 404 and response.json()["error"]["code"] == "endpoint_unknown"


def test_body_key_is_used_but_never_stored():
    world = World()
    seen = []

    def inspect(request):
        seen.append((request.method, any(BODY_KEY in value for value in request.headers.values())))

    world.probe(inspect=inspect)
    response = world.test(body={"api_key": BODY_KEY})
    assert response.status_code == 200 and response.json()["key_source"] == "body"
    assert seen == [("GET", True)]
    assert world.uow.credentials._rows == {}


def test_store_precedes_env_and_records_test(monkeypatch):
    world = World()
    created = world.create()
    monkeypatch.setenv("TEST_PROVIDER_KEY", ENV_KEY)
    seen = []

    def inspect(request):
        seen.append(any(STORE_KEY in value for value in request.headers.values()))

    world.probe(inspect=inspect)
    response = world.test()
    assert response.status_code == 200 and response.json()["key_source"] == "store"
    assert seen == [True]
    assert world.uow.credentials.audit[-1].action == "tested"
    assert world.uow.credentials._rows[created["id"]].last_test_status == "ok"


def test_env_used_when_no_row_and_empty_env_means_none(monkeypatch):
    world = World()
    seen = []

    def inspect(request):
        seen.append(any(ENV_KEY in value for value in request.headers.values()))

    world.probe(inspect=inspect)
    monkeypatch.setenv("TEST_PROVIDER_KEY", ENV_KEY)
    assert world.test().json()["key_source"] == "env"
    monkeypatch.setenv("TEST_PROVIDER_KEY", "")
    response = world.test()
    assert response.status_code == 200 and response.json()["key_source"] == "none"
    monkeypatch.setenv("TEST_PROVIDER_KEY", "malformed key")
    response = world.test()
    assert response.status_code == 200 and response.json()["key_source"] == "none"
    assert seen == [True, False, False]


def test_ollama_needs_no_key_and_auth_failure_is_recorded():
    world = World()
    world.probe()
    response = world.test("ollama-local")
    assert response.status_code == 200 and response.json()["status"] == "ok"
    world.create()
    world.probe(status=401)
    assert world.test().json()["status"] == "auth_failed"
    assert world.uow.credentials.audit[-1].action == "tested"
    assert world.uow.credentials._rows[next(iter(world.uow.credentials._rows))].last_test_status == "auth_failed"


def test_no_uow_during_transport_and_no_secret_leaks(caplog, monkeypatch):
    world = World()
    world.create()
    monkeypatch.setenv("TEST_PROVIDER_KEY", ENV_KEY)
    entered = 0
    caplog.set_level(logging.DEBUG)
    active = False
    original = world.uow

    class TrackedContext:
        def __init__(self, context):
            self.context = context

        async def __aenter__(self):
            nonlocal active, entered
            entered += 1
            unit = await self.context.__aenter__()
            active = True
            return unit

        async def __aexit__(self, *args):
            nonlocal active
            try:
                return await self.context.__aexit__(*args)
            finally:
                active = False

    class TrackedFactory:
        def __call__(self, *args, **kwargs):
            return TrackedContext(original(*args, **kwargs))

    world.app.dependency_overrides[deps.get_uow] = lambda: TrackedFactory()
    seen = []

    def inspect(request):
        assert active is False
        seen.append(request.method)

    world.probe(inspect=inspect)
    response = world.test()
    assert response.status_code == 200
    assert response.json()["key_source"] == "store"
    assert seen == ["GET"]
    assert entered >= 2
    for key in (BODY_KEY, STORE_KEY, ENV_KEY):
        assert key not in response.text and key not in caplog.text
        assert all(key not in repr(audit) for audit in world.uow.credentials.audit)


def test_other_tenant_row_is_never_used_or_touched(monkeypatch):
    world = World()
    created = world.create()
    row = world.uow.credentials._rows[created["id"]]
    before = (row.last_test_status, row.last_tested_at)
    audits = len(world.uow.credentials.audit)
    monkeypatch.setenv("TEST_PROVIDER_KEY", ENV_KEY)
    tenant_b = str(uuid.uuid4())
    world.app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_b, ("project-b",), "admin-b", roles=frozenset({"admin"})
    )
    seen = []

    def inspect(request):
        seen.append(
            (any(ENV_KEY in v for v in request.headers.values()), any(STORE_KEY in v for v in request.headers.values()))
        )

    world.probe(inspect=inspect)
    response = world.test()
    assert response.status_code == 200 and response.json()["key_source"] == "env"
    assert seen == [(True, False)]
    assert (row.last_test_status, row.last_tested_at) == before
    assert len(world.uow.credentials.audit) == audits
    assert all(audit.action != "tested" for audit in world.uow.credentials.audit)
