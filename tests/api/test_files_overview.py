from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api import deps
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.testing import InMemoryDocumentRepository
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_ingestion.intake import IntakeService
from rag_foundry_storage.local_store import LocalObjectStore


async def _chunks(data: bytes):
    yield data


@pytest.fixture
def files_env(tmp_path):
    tenant_id = str(uuid.uuid4())
    scope_a = Scope(tenant_id=tenant_id, project_id=str(uuid.uuid4()))
    scope_b = Scope(tenant_id=tenant_id, project_id=str(uuid.uuid4()))
    repo = InMemoryDocumentRepository([scope_a, scope_b])
    intake = IntakeService(
        LocalObjectStore(tmp_path / "objects"), InMemoryUnitOfWorkFactory(documents=repo), max_bytes=1000
    )
    views = {}
    seen_scopes: list[Scope] = []

    class Extraction:
        async def list_views(self, scope, version_id):
            seen_scopes.append(scope)
            return views.get(version_id, [])

    app = create_app(Settings(environment="test"))
    app.dependency_overrides[deps.get_intake_service] = lambda: intake
    app.dependency_overrides[deps.get_extraction_service] = lambda: Extraction()
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=tenant_id,
        project_ids=(scope_a.project_id, scope_b.project_id),
        actor_id="a",
    )
    client = TestClient(app)
    client.seen_scopes = seen_scopes
    return client, intake, views, scope_a, scope_b


def _ingest(intake, scope, data: bytes, filename: str, document_id: str | None = None):
    return asyncio.run(
        intake.ingest(
            scope,
            _chunks(data),
            media_type="text/plain",
            filename=filename,
            document_id=document_id,
        )
    )


def _url(scope: Scope) -> str:
    return f"/api/v1/projects/{scope.project_id}/files"


def test_empty_project_returns_empty_page(files_env):
    client, _, _, scope_a, _ = files_env
    response = client.get(_url(scope_a))
    assert response.status_code == 200
    assert response.json() == {"items": [], "offset": 0, "limit": 25}


def test_text_file_with_view_is_ready_and_page_count_is_null(files_env):
    client, intake, views, scope_a, _ = files_env
    outcome = _ingest(intake, scope_a, b"hello", "hello.txt")
    views[outcome.version.id] = [SimpleNamespace(page_count=None, created_at=datetime.now(UTC))]

    response = client.get(_url(scope_a))
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["name"] == "hello.txt"
    assert item["media_type"] == "text/plain"
    assert item["latest_version_id"] == outcome.version.id
    assert item["version_count"] == 1
    assert item["status"] == "ready" and item["page_count"] is None
    assert item["added_at"] == item["updated_at"]


def test_latest_version_without_view_is_not_read_and_versions_are_counted(files_env):
    client, intake, _, scope_a, _ = files_env
    first = _ingest(intake, scope_a, b"first", "two.txt")
    second = _ingest(intake, scope_a, b"second", "two.txt", first.document.id)

    response = client.get(_url(scope_a))
    item = response.json()["items"][0]
    assert item["latest_version_id"] == second.version.id
    assert item["version_count"] == 2
    assert item["media_type"] == "text/plain"
    assert item["status"] == "not_read" and item["page_count"] is None


def test_paging_uses_offset_and_limit(files_env):
    client, intake, _, scope_a, _ = files_env
    docs = [
        _ingest(intake, scope_a, b"one", "one.txt").document,
        _ingest(intake, scope_a, b"two", "two.txt").document,
    ]
    expected = [d.id for d in sorted(docs, key=lambda d: (d.created_at, d.id))]

    first_page = client.get(_url(scope_a), params={"offset": 0, "limit": 1}).json()
    second_page = client.get(_url(scope_a), params={"offset": 1, "limit": 1}).json()
    assert first_page["limit"] == second_page["limit"] == 1
    assert first_page["items"][0]["document_id"] == expected[0]
    assert second_page["items"][0]["document_id"] == expected[1]


def test_document_without_versions_is_skipped(files_env, monkeypatch):
    client, intake, _, scope_a, _ = files_env
    _ingest(intake, scope_a, b"hello", "hello.txt")

    async def no_versions(scope, document_id):
        return []

    monkeypatch.setattr(intake, "list_versions", no_versions)
    response = client.get(_url(scope_a))
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_extraction_receives_requested_project_scope(files_env):
    client, intake, _, scope_a, scope_b = files_env
    _ingest(intake, scope_a, b"a", "a.txt")
    _ingest(intake, scope_b, b"b", "b.txt")

    assert client.get(_url(scope_b)).status_code == 200
    assert client.seen_scopes == [scope_b]


def test_project_documents_are_isolated(files_env):
    client, intake, _, scope_a, scope_b = files_env
    in_b = _ingest(intake, scope_b, b"private to b", "b.txt")

    list_a = client.get(_url(scope_a))
    assert list_a.status_code == 200
    assert list_a.json()["items"] == []
    list_b = client.get(_url(scope_b))
    assert list_b.status_code == 200
    assert [i["document_id"] for i in list_b.json()["items"]] == [in_b.document.id]
    unknown = client.get(f"/api/v1/projects/{uuid.uuid4()}/files")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 51}, {"offset": -1}])
def test_paging_rejects_invalid_values(files_env, params):
    client, _, _, scope_a, _ = files_env
    assert client.get(_url(scope_a), params=params).status_code == 422
