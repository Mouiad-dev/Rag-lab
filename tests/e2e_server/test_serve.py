import importlib.util
import json
import secrets
import sys
import time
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


def _upload(client, auth, text, name="new.md"):
    return client.post(
        f"/api/v1/projects/{PROJECT}/documents",
        files={"file": (name, text.encode(), "text/markdown")},
        headers=auth,
    )


def _wait(client, auth, done):
    deadline = time.monotonic() + 20
    seen = []
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/projects/{PROJECT}/pipeline-status", headers=auth)
        assert response.status_code == 200, response.text
        seen.append(response.json())
        if done(seen[-1]):
            return seen
        time.sleep(0.02)
    raise AssertionError("the pipeline did not reach the expected state in time")


def test_uploaded_file_is_read_indexed_with_progress_and_cited(password):
    app = serve.build_app(password, embed_delay_ms=60, batch_size=1)
    with TestClient(app, base_url="https://testserver") as client:
        auth = {"Authorization": f"Bearer {_login(client, password).json()['access_token']}"}
        base = f"/api/v1/projects/{PROJECT}"
        before = client.get(f"{base}/pipeline-status", headers=auth).json()
        assert before["files"]["count"] == before["index"]["ready"]["files"] == 2
        assert before["index"]["files_not_indexed"] == 0 and before["jobs"] == []

        fact = "The Quillmark lighthouse keeper feeds eleven grey herons at noon."
        added = _upload(client, auth, "# Lighthouse\n\n" + fact)
        assert added.status_code in (200, 201), added.text
        body = added.json()
        waiting = client.get(f"{base}/pipeline-status", headers=auth).json()
        assert waiting["reading"]["files_waiting"] == 1

        extraction = f"{base}/documents/{body['document_id']}/versions/{body['version_id']}/extractions"
        assert client.post(extraction, headers=auth).status_code == 202
        read = _wait(client, auth, lambda s: s["reading"]["files_waiting"] == 0)[-1]
        assert read["reading"]["files_read"] == 3 and read["index"]["files_not_indexed"] == 1

        started = client.post(f"{base}/index-versions", headers=auth)
        assert started.status_code == 202, started.text
        old_id = before["index"]["ready"]["id"]
        seen = _wait(client, auth, lambda s: s["index"]["ready"]["id"] != old_id)
        builds = [s["index"]["building"] for s in seen if s["index"]["building"]]
        saved = [b["chunks_saved"] for b in builds]
        ready = seen[-1]["index"]["ready"]
        assert saved == sorted(saved) and len(set(saved)) >= 2
        assert {b["chunks_planned"] for b in builds} == {ready["chunk_count"]}
        assert ready["files"] == 3 and seen[-1]["index"]["files_not_indexed"] == 0

        question = {
            "question": "What does the Quillmark lighthouse keeper feed at noon?",
            "technique_id": "R02",
            "index_version_id": ready["id"],
            "min_score": 0.0,
        }
        run_id = client.post(f"{base}/runs:stream", json=question, headers=auth).json()["run_id"]
        frames = _frames(client.get(f"{base}/runs/{run_id}/events", headers=auth).text)
        answer = frames[-1]["json"]["data"]["response"]
        assert "eleven grey herons" in answer["answer"]
        markers = {c["marker"] for c in answer["citations"]}
        cited = [a["source"]["document_id"] for e in answer["evidence"] if e["marker"] in markers for a in e["anchors"]]
        assert cited and set(cited) == {body["document_id"]}


def test_logout_then_refresh_is_refused(client, password):
    _login(client, password)
    assert client.post("/api/v1/auth/logout", headers=CSRF).status_code == 204
    assert client.post("/api/v1/auth/refresh", headers=CSRF).status_code == 401


def test_non_loopback_host_exits_non_zero(monkeypatch, password):
    monkeypatch.setenv(serve.PASSWORD_ENV, password)
    assert serve.main(["--host", "0.0.0.0", "--port", "8765"]) != 0


@pytest.mark.parametrize("extra", [["--batch-size", "0"], ["--embed-delay-ms", "-1"]])
def test_bad_speed_options_exit_non_zero(monkeypatch, password, extra):
    monkeypatch.setenv(serve.PASSWORD_ENV, password)
    assert serve.main(["--port", "8765", *extra]) != 0


def test_missing_password_exits_non_zero(monkeypatch):
    monkeypatch.delenv(serve.PASSWORD_ENV, raising=False)
    assert serve.main(["--port", "8765"]) != 0
