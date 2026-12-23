import importlib.util
import json
import secrets
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

_spec = importlib.util.spec_from_file_location("e2e_serve", Path(__file__).with_name("serve.py"))
serve = importlib.util.module_from_spec(_spec)
sys.modules["e2e_serve"] = serve
_spec.loader.exec_module(serve)

CSRF = {"X-RAG-Foundry-CSRF": "1"}
PROJECT = serve.SCOPE.project_id


@pytest.fixture
def password():
    return secrets.token_urlsafe(18)


@pytest.fixture
def client(password):
    info = {}
    app = serve.build_app(password, info)
    # The refresh cookie is Secure, so talk to the app over https.
    with TestClient(app, base_url="https://testserver") as c:
        c.info = info
        yield c


def _login(client, password):
    return client.post("/api/v1/auth/login", json={"username": "e2e-admin", "password": password}, headers=CSRF)


def _frames(text):
    out = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        event, data = None, []
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
        if event:
            out.append({"event": event, "json": json.loads("".join(data)) if data else None})
    return out


def test_login_returns_token_and_cookie(client, password):
    r = _login(client, password)
    assert r.status_code == 200
    assert r.json()["access_token"]
    assert "ragf_refresh" in client.cookies
    bad = client.post("/api/v1/auth/login", json={"username": "e2e-admin", "password": "x" + password}, headers=CSRF)
    assert bad.status_code == 401


def test_ask_streams_stages_deltas_and_answer_with_anchor_then_usage(client, password):
    token = _login(client, password).json()["access_token"]
    auth = {"Authorization": f"Bearer {token}"}
    runs = f"/api/v1/projects/{PROJECT}/runs"
    body = {
        "question": "How often does the Port Sallow observatory record sea levels?",
        "technique_id": "R02",
        "index_version_id": client.info["index_version_id"],
        "min_score": 0.0,
    }
    started = client.post(runs + ":stream", json=body, headers=auth)
    assert started.status_code == 202
    run_id = started.json()["run_id"]
    events = client.get(f"{runs}/{run_id}/events", headers=auth)
    assert events.status_code == 200
    frames = _frames(events.text)
    kinds = [f["event"] for f in frames]
    assert "stage" in kinds and "answer_delta" in kinds and kinds[-1] == "run_completed"
    response = frames[-1]["json"]["data"]["response"]
    assert response["status"] == "answered"
    assert "17 minutes" in response["answer"]
    assert any(e["used"] and e["anchors"] for e in response["evidence"])
    usage = client.get(f"/api/v1/projects/{PROJECT}/usage/runs/{run_id}", headers=auth)
    assert usage.status_code == 200


def test_logout_then_refresh_is_refused(client, password):
    _login(client, password)
    assert client.post("/api/v1/auth/logout", headers=CSRF).status_code == 204
    assert client.post("/api/v1/auth/refresh", headers=CSRF).status_code == 401


def test_non_loopback_host_exits_non_zero(monkeypatch, password):
    monkeypatch.setenv(serve.PASSWORD_ENV, password)
    assert serve.main(["--host", "0.0.0.0", "--port", "8765"]) != 0


def test_missing_password_exits_non_zero(monkeypatch):
    monkeypatch.delenv(serve.PASSWORD_ENV, raising=False)
    assert serve.main(["--port", "8765"]) != 0
