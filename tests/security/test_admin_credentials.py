"""Secret handling and tenant scope for the admin provider credential API."""

from __future__ import annotations

import base64
import logging
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from rag_foundry_api import deps
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.credentials import CredentialService
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_storage.secret_cipher import AesGcmSecretCipher

BASE = "/api/v1/admin/credentials"
KEY = "test-provider-key-48a7"


class World:
    def __init__(self, *, store: bool = True):
        self.tenant_a, self.tenant_b = str(uuid.uuid4()), str(uuid.uuid4())
        self.uow = InMemoryUnitOfWorkFactory()
        self.now = datetime.now(UTC).replace(microsecond=0)
        secret = base64.urlsafe_b64encode(__import__("secrets").token_bytes(32)).decode().rstrip("=")
        settings = Settings(environment="test", secrets_key=SecretStr(secret))
        cipher = AesGcmSecretCipher.from_settings(settings) if store else None
        endpoints = [
            SimpleNamespace(
                id="anthropic-main",
                adapter="anthropic",
                local=False,
                base_url="https://api.example.test/v1",
                api_key_env=None,
            ),
            SimpleNamespace(
                id="ollama-local", adapter="ollama", local=True, base_url="http://localhost:11434", api_key_env=None
            ),
        ]
        config = SimpleNamespace(endpoints=endpoints)
        self.container = SimpleNamespace(
            providers_file="loaded",
            providers_config=config,
            secret_cipher=cipher,
            credentials=CredentialService(cipher) if cipher else None,
        )
        self.app = create_app(Settings(environment="test"))
        self.app.dependency_overrides[deps.get_uow] = lambda: self.uow
        self.app.dependency_overrides[deps.get_container] = lambda: self.container
        self.app.dependency_overrides[deps.get_clock] = lambda: lambda: self.now
        self.identity = AuthContext(self.tenant_a, ("project-a",), "admin-a", roles=frozenset({"admin"}))
        self.app.dependency_overrides[get_auth_context] = lambda: self.identity
        self.client = TestClient(self.app)

    def as_identity(self, tenant: str, role: str):
        self.identity = AuthContext(tenant, ("project-a",), f"actor-{role}", roles=frozenset({role}))

    def create(self, key=KEY, endpoint="anthropic-main"):
        return self.client.post(BASE, json={"endpoint_id": endpoint, "name": "Primary", "api_key": key})


def test_member_gets_403_on_every_route():
    world = World()
    row = world.create().json()
    world.as_identity(world.tenant_a, "member")
    for method, path, body in (
        ("GET", BASE, None),
        ("POST", BASE, {"endpoint_id": "anthropic-main", "name": "N", "api_key": KEY}),
        ("PATCH", f"{BASE}/{row['id']}", {"name": "N"}),
        ("DELETE", f"{BASE}/{row['id']}", None),
    ):
        response = world.client.request(method, path, json=body)
        assert response.status_code == 403 and response.json()["error"]["code"] == "admin_required"


def test_create_list_rename_delete_happy_path_and_audit_rows():
    world = World()
    created = world.create()
    assert created.status_code == 201 and created.headers["cache-control"] == "no-store"
    assert created.json()["has_key"] is True and created.json()["last4"] == KEY[-4:]
    assert KEY not in created.text
    credential_id = created.json()["id"]
    listed = world.client.get(BASE)
    endpoint = next(e for e in listed.json()["endpoints"] if e["endpoint_id"] == "anthropic-main")
    assert endpoint["key_source"] == "store" and endpoint["credential"]["id"] == credential_id
    assert KEY not in listed.text
    renamed = world.client.patch(f"{BASE}/{credential_id}", json={"name": "Renamed"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Renamed"
    deleted = world.client.delete(f"{BASE}/{credential_id}")
    assert deleted.status_code == 204
    assert [a.action for a in world.uow.credentials.audit] == ["created", "renamed", "deleted"]
    assert all(KEY not in repr(a) for a in world.uow.credentials.audit)


def test_replacing_key_resets_test_status_and_last4():
    world = World()
    created = world.create().json()
    row = world.uow.credentials._rows[created["id"]]
    world.uow.credentials._rows[created["id"]] = __import__("dataclasses").replace(
        row, last_test_status="ok", last_tested_at=world.now
    )
    next_key = "replacement-key-b219"
    replaced = world.client.patch(f"{BASE}/{created['id']}", json={"api_key": next_key})
    assert replaced.status_code == 200
    assert replaced.json()["last_test_status"] == "not_tested"
    assert replaced.json()["last_tested_at"] is None and replaced.json()["last4"] == next_key[-4:]


def test_all_responses_headers_and_debug_logs_exclude_keys(caplog):
    world = World()
    caplog.set_level(logging.DEBUG)
    created = world.create()
    credential_id = created.json()["id"]
    replacement = "new-key-never-logged-70df"
    responses = [
        created,
        world.client.get(BASE),
        world.client.patch(f"{BASE}/{credential_id}", json={"name": "Changed"}),
        world.client.patch(f"{BASE}/{credential_id}", json={"api_key": replacement}),
        world.client.delete(f"{BASE}/{credential_id}"),
    ]
    for response in responses:
        for secret in (KEY, replacement):
            assert secret not in response.text
            assert secret not in repr(dict(response.headers))
            assert secret not in caplog.text


@pytest.mark.parametrize("endpoint", ["ollama-local", "not-configured"])
def test_key_rejected_for_ollama_or_unknown_endpoint(endpoint):
    response = World().create(endpoint=endpoint)
    assert response.status_code == 422 and response.json()["error"]["code"] == "endpoint_not_allowed"


def test_other_tenant_credential_is_not_found():
    world = World()
    created = world.create().json()
    world.as_identity(world.tenant_b, "admin")
    path = f"{BASE}/{created['id']}"
    assert world.client.patch(path, json={"name": "Hidden"}).status_code == 404
    assert world.client.delete(path).status_code == 404
    listed = world.client.get(BASE).json()
    endpoint = next(e for e in listed["endpoints"] if e["endpoint_id"] == "anthropic-main")
    assert endpoint["credential"] is None and endpoint["key_source"] != "store"
    assert world.create().status_code == 201


def test_store_off_disables_writes_but_get_reports_env_only():
    world = World(store=False)
    assert world.client.get(BASE).json()["store_enabled"] is False
    for response in (
        world.create(),
        world.client.patch(f"{BASE}/{uuid.uuid4()}", json={"name": "N"}),
        world.client.delete(f"{BASE}/{uuid.uuid4()}"),
    ):
        assert response.status_code == 503 and response.json()["error"]["code"] == "key_store_disabled"


def test_oversized_key_validation_does_not_echo_key():
    oversized = "oversized-secret-" + "x" * 600
    response = World().create(key=oversized)
    assert response.status_code == 422
    assert oversized not in response.text


def test_patch_name_and_key_writes_both_audit_rows():
    world = World()
    credential_id = world.create().json()["id"]
    response = world.client.patch(f"{BASE}/{credential_id}", json={"name": "Both", "api_key": "both-secret-5521"})
    assert response.status_code == 200 and response.json()["name"] == "Both"
    assert [a.action for a in world.uow.credentials.audit][1:] == ["key_replaced", "renamed"]


def test_key_with_newline_is_rejected_without_echo():
    bad = "line-one-secret\nline-two"
    response = World().create(key=bad)
    assert response.status_code == 422
    assert "line-one-secret" not in response.text and "line-two" not in response.text


def test_get_is_no_store():
    assert World().client.get(BASE).headers["cache-control"] == "no-store"


def test_each_write_has_exactly_one_audit_row_without_key():
    world = World()
    created = world.create().json()
    credential_id = created["id"]
    world.client.patch(f"{BASE}/{credential_id}", json={"name": "Renamed"})
    world.client.patch(f"{BASE}/{credential_id}", json={"api_key": "new-secret-8831"})
    world.client.delete(f"{BASE}/{credential_id}")
    audit = world.uow.credentials.audit
    assert [row.action for row in audit] == ["created", "renamed", "key_replaced", "deleted"]
    assert all(KEY not in repr(row) and "new-secret-8831" not in repr(row) for row in audit)
