import hashlib
import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from rag_foundry_api import container as container_module
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.catalogue import CatalogueEntryView
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_techniques.catalogue import TechniqueEntry, load_catalogue

TENANT = str(uuid.uuid4())
PROJECT = str(uuid.uuid4())
OTHER = str(uuid.uuid4())
CATALOGUE_PATH = Path(__file__).resolve().parents[2] / "config" / "techniques.json"


def _sha() -> str:
    return hashlib.sha256(CATALOGUE_PATH.read_bytes()).hexdigest()


def _client(request, monkeypatch=None, indexing_unavailable=False):
    if indexing_unavailable:
        monkeypatch.setattr(container_module, "_load_indexing_techniques", lambda settings: None)
    app = create_app(Settings(environment="test", database_url=None))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=TENANT, project_ids=(PROJECT,), actor_id="test"
    )
    client = TestClient(app)
    client.__enter__()
    request.addfinalizer(lambda: client.__exit__(None, None, None))
    return client


def _get(client, project=PROJECT):
    return client.get(f"/api/v1/projects/{project}/catalogue/techniques")


def test_lists_every_catalogue_entry(request):
    expected = load_catalogue(CATALOGUE_PATH)
    response = _get(_client(request))
    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == expected.schema_version
    assert body["total"] == len(body["entries"]) == len(expected.entries)
    assert [e["id"] for e in body["entries"]] == list(expected.ids())
    assert len({e["id"] for e in body["entries"]}) == body["total"]
    assert sum(body["counts_by_status"].values()) == body["total"]
    assert sum(body["counts_by_catalog_status"].values()) == body["total"]
    assert body["allowed_plugin_kinds"] == {k: list(v) for k, v in expected.allowed_plugin_kinds}


def test_entry_round_trips_every_field(request):
    assert set(CatalogueEntryView.model_fields) == set(TechniqueEntry.model_fields)
    expected = load_catalogue(CATALOGUE_PATH)
    body = _get(_client(request)).json()
    for raw, entry in zip(body["entries"], expected.entries, strict=True):
        assert raw == entry.model_dump()


def test_other_project_matches_unknown_project(request):
    client = _client(request)
    other = _get(client, OTHER)
    unknown = _get(client, str(uuid.uuid4()))
    assert other.status_code == unknown.status_code == 404
    a, b = other.json(), unknown.json()
    a["error"].pop("request_id", None)
    b["error"].pop("request_id", None)
    assert a == b


def test_missing_catalogue_is_503(request, monkeypatch):
    response = _get(_client(request, monkeypatch, indexing_unavailable=True))
    assert response.status_code == 503
    assert "technique_registry_unavailable" in response.text


def test_route_does_not_modify_catalogue_file(request):
    before = _sha()
    client = _client(request)
    _get(client)
    _get(client, OTHER)
    assert _sha() == before
