import json
import logging
import uuid

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.main import create_app
from rag_foundry_api.settings_view import origin
from rag_foundry_core.settings import Settings

TENANT = str(uuid.uuid4())
PROJECT = str(uuid.uuid4())
OTHER = str(uuid.uuid4())
SENTINEL = "sk-SENTINEL-abcdef123456"
KEY_VAR = "RF_TEST_SETTINGS_KEY"


def _profile(id_, provider, kind, local, **caps):
    return {
        "id": id_,
        "provider": provider,
        "model": "m",
        "kind": kind,
        "capabilities": {"local": local, **caps},
    }


def _write_config(tmp_path):
    data = {
        "schema_version": 1,
        "endpoints": [
            {"id": "fake", "adapter": "fake", "local": True},
            {
                "id": "cloud",
                "adapter": "anthropic",
                "base_url": "https://api.example.test/v1/secretpath",
                "api_key_env": KEY_VAR,
                "local": False,
            },
        ],
        "profiles": [
            _profile("fake-chat", "fake", "chat", True),
            _profile("cloud-chat", "cloud", "chat", False, structured_output=True),
        ],
        "stages": {"generator": "cloud-chat"},
    }
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _client(request, **kwargs):
    # No real database unless a test asks for one, whatever the shell environment holds.
    settings = Settings(environment="test", **{"database_url": None, **kwargs})
    app = create_app(settings)
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=TENANT, project_ids=(PROJECT,), actor_id="test"
    )
    client = TestClient(app)
    client.__enter__()
    request.addfinalizer(lambda: client.__exit__(None, None, None))
    return client


def _get(client, project=PROJECT):
    return client.get(f"/api/v1/projects/{project}/settings/providers")


def test_origin_helper():
    assert origin("https://api.example.test/v1/secretpath?x=1") == "https://api.example.test"
    assert origin("http://u:p@127.0.0.1:11434/secretpath") == "http://127.0.0.1:11434"
    assert origin(None) is None
    assert origin("not a url") is None


def test_unset_lists_api_models_and_hides_path(request):
    client = _client(request, ollama_base_url="http://127.0.0.1:11434/secretpath", database_url=None)
    response = _get(client)
    assert response.status_code == 200
    body = response.json()
    assert body["key_status_scope"] == "api_process"
    assert body["providers_file"]["status"] == "unset"
    assert body["providers_file"]["used_by"] == ["worker_jobs"]
    assert body["providers_file"]["endpoints"] == []
    kinds = {m["kind"] for m in body["api_models"]}
    assert kinds == {"chat", "embedding"}
    for model in body["api_models"]:
        assert model["origin"] == "http://127.0.0.1:11434"
        assert model["key_status"] == "not_required"
        assert model["used_by"] == ["runs", "retrieval_preview"]
    assert "secretpath" not in response.text
    chat = next(m for m in body["api_models"] if m["kind"] == "chat")
    assert chat["capabilities"]["vision"] is False


def test_loaded_file_key_present_without_leak(request, tmp_path, monkeypatch, caplog):
    monkeypatch.setenv(KEY_VAR, SENTINEL)
    client = _client(request, providers_config_path=_write_config(tmp_path))
    with caplog.at_level(logging.DEBUG):
        response = _get(client)
    body = response.json()
    assert body["providers_file"]["status"] == "loaded"
    endpoints = {e["id"]: e for e in body["providers_file"]["endpoints"]}
    assert endpoints["cloud"]["key_status"] == "present"
    assert endpoints["cloud"]["api_key_env"] == KEY_VAR
    assert endpoints["cloud"]["origin"] == "https://api.example.test"
    assert endpoints["fake"]["origin"] is None
    assert endpoints["fake"]["key_status"] == "not_required"
    assert body["providers_file"]["stages"] == {"generator": "cloud-chat"}
    assert len(body["providers_file"]["profiles"]) == 2
    assert SENTINEL not in response.text
    assert SENTINEL not in caplog.text
    assert "secretpath" not in response.text


@pytest.mark.parametrize("value", [None, "", "   ", "has space"])
def test_key_missing_variants(request, tmp_path, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(KEY_VAR, raising=False)
    else:
        monkeypatch.setenv(KEY_VAR, value)
    client = _client(request, providers_config_path=_write_config(tmp_path))
    endpoints = {e["id"]: e for e in _get(client).json()["providers_file"]["endpoints"]}
    assert endpoints["cloud"]["key_status"] == "missing"


def test_status_is_computed_per_request(request, tmp_path, monkeypatch):
    monkeypatch.delenv(KEY_VAR, raising=False)
    client = _client(request, providers_config_path=_write_config(tmp_path))
    assert _get(client).json()["providers_file"]["endpoints"][1]["key_status"] == "missing"
    monkeypatch.setenv(KEY_VAR, SENTINEL)
    assert _get(client).json()["providers_file"]["endpoints"][1]["key_status"] == "present"


def test_invalid_file_keeps_api_up(request, tmp_path, caplog):
    bad = tmp_path / "secret-dir-name.json"
    bad.write_text('{"schema_version": 1, "oops": "SECRETPROBLEM"}', encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        client = _client(request, providers_config_path=bad, database_url=None)
    assert client.get("/health").status_code == 200
    response = _get(client)
    assert response.status_code == 200
    body = response.json()
    assert body["providers_file"]["status"] == "invalid"
    assert body["providers_file"]["endpoints"] == []
    assert len(body["api_models"]) == 2
    assert "secret-dir-name" not in response.text
    assert "SECRETPROBLEM" not in response.text
    assert "providers_config_invalid" in caplog.text
    assert "secret-dir-name" not in caplog.text
    assert "SECRETPROBLEM" not in caplog.text


def test_missing_file_is_invalid(request, tmp_path):
    client = _client(request, providers_config_path=tmp_path / "nope.json")
    assert _get(client).json()["providers_file"]["status"] == "invalid"


def test_other_and_unknown_project_same_404(request):
    client = _client(request)
    other = _get(client, OTHER)
    unknown = _get(client, "not-a-project")
    assert other.status_code == unknown.status_code == 404
    a, b = other.json(), unknown.json()
    a["error"].pop("request_id")
    b["error"].pop("request_id")
    assert a == b


def test_reranker_listed_with_availability_and_folder_name_only(request, tmp_path, monkeypatch):
    import rag_foundry_api.container as container_module

    model_dir = tmp_path / "private-parent-dir" / "bge-reranker-test"
    model_dir.mkdir(parents=True)
    monkeypatch.setattr(container_module.importlib.util, "find_spec", lambda name, *a, **k: None)
    client = _client(request, rerank_model_dir=model_dir)
    response = _get(client)
    reranker = next(m for m in response.json()["api_models"] if m["kind"] == "reranker")
    assert reranker["model"] == "bge-reranker-test"
    assert reranker["local"] is True and reranker["available"] is False
    assert reranker["used_by"] == ["retrieval_preview"]
    assert "private-parent-dir" not in response.text and str(tmp_path) not in response.text


def test_reranker_available_true_when_folder_and_packages_present(request, tmp_path, monkeypatch):
    import rag_foundry_api.container as container_module

    monkeypatch.setattr(container_module.importlib.util, "find_spec", lambda name, *a, **k: object())
    client = _client(request, rerank_model_dir=tmp_path)
    reranker = next(m for m in _get(client).json()["api_models"] if m["kind"] == "reranker")
    assert reranker["available"] is True


def test_reranker_absent_from_view_when_dir_unset(request):
    client = _client(request)
    assert all(m["kind"] != "reranker" for m in _get(client).json()["api_models"])
