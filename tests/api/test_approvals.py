import asyncio
import dataclasses
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.approvals import get_clock
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_uow
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.approval_testing import HASH_A, HASH_B, make_request
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
OTHER = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
SCRIPT = '{"body":"<script>alert(1)</script>"}'


class Env:
    now = T0


@pytest.fixture
def env(request):
    env = Env()
    env.uow = InMemoryUnitOfWorkFactory()
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id, OTHER.project_id), actor_id="approver-1"
    )
    app.dependency_overrides[get_uow] = lambda: env.uow
    app.dependency_overrides[get_clock] = lambda: lambda: env.now
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


def _repo(env):
    return env.uow.approvals


def _add(env, scope=SCOPE, **kwargs):
    request = make_request(scope, **kwargs)
    asyncio.run(_repo(env).create(request))
    return request


def _url(scope=SCOPE, suffix=""):
    return f"/api/v1/projects/{scope.project_id}/approvals{suffix}"


def _decide(env, approval_id, decision="approve", sha=HASH_A, scope=SCOPE):
    return env.client.post(_url(scope, f"/{approval_id}/decision"), json={"decision": decision, "args_sha256": sha})


def _strip(body):
    body = dict(body)
    body["error"] = {k: v for k, v in body["error"].items() if k != "request_id"}
    return body


def test_list_pending_excludes_expired_and_expired_filter(env):
    live = _add(env, requested_at=T0)
    old = _add(env, requested_at=T0 - timedelta(hours=2))
    pending = env.client.get(_url(suffix="?status=pending")).json()
    assert [r["id"] for r in pending] == [live.id]
    expired = env.client.get(_url(suffix="?status=expired")).json()
    assert [r["id"] for r in expired] == [old.id]
    assert expired[0]["status"] == "expired"


def test_list_newest_first_and_view_fields(env):
    first = _add(env, requested_at=T0 - timedelta(minutes=5))
    second = _add(env, requested_at=T0, run_id="run-1")
    rows = env.client.get(_url()).json()
    assert [r["id"] for r in rows] == [second.id, first.id]
    assert set(rows[0]) == {
        "id", "source_id", "tool", "args_json", "args_sha256", "call_actor", "run_id",
        "requested_at", "expires_at", "status", "decided_by", "decided_at", "self_decided",
    }  # fmt: skip
    assert rows[0]["run_id"] == "run-1" and rows[0]["decided_by"] is None


def test_list_limit_and_bad_status(env):
    assert env.client.get(_url(suffix="?limit=101")).status_code == 422
    assert env.client.get(_url(suffix="?limit=0")).status_code == 422
    assert env.client.get(_url(suffix="?status=bogus")).status_code == 422
    for _ in range(3):
        _add(env)
    assert len(env.client.get(_url(suffix="?limit=2")).json()) == 2


def test_list_is_project_scoped(env):
    _add(env, OTHER)
    assert env.client.get(_url()).json() == []


def test_approve_uses_auth_actor_and_second_decision_conflicts(env):
    row = _add(env)
    resp = _decide(env, row.id)
    assert resp.status_code == 200
    body = resp.json()
    assert (body["status"], body["decided_by"]) == ("approved", "approver-1")
    assert body["decided_at"] is not None
    for decision in ("approve", "reject"):
        again = _decide(env, row.id, decision)
        assert again.status_code == 409 and again.json()["error"]["code"] == "approval_not_pending"


def test_reject(env):
    row = _add(env)
    body = _decide(env, row.id, "reject").json()
    assert (body["status"], body["decided_by"]) == ("rejected", "approver-1")
    assert env.client.get(_url(suffix="?status=rejected")).json()[0]["id"] == row.id


def test_expired_decision_conflicts_and_row_stays_pending(env):
    row = _add(env)
    env.now = row.expires_at
    resp = _decide(env, row.id)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "approval_expired"
    stored = asyncio.run(_repo(env).get(SCOPE, row.id))
    assert (stored.status, stored.decided_by, stored.decided_at) == ("pending", None, None)


def test_hash_mismatch_conflicts_and_stays_pending(env):
    row = _add(env)
    resp = _decide(env, row.id, sha=HASH_B)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "approval_args_changed"
    assert env.client.get(_url(suffix="?status=pending")).json()[0]["id"] == row.id


def test_other_scope_and_unknown_are_identical_404(env):
    row = _add(env, OTHER)
    foreign = _decide(env, row.id)
    unknown = _decide(env, str(uuid.uuid4()))
    malformed = _decide(env, "not-a-uuid")
    assert foreign.status_code == unknown.status_code == malformed.status_code == 404
    assert _strip(foreign.json()) == _strip(unknown.json()) == _strip(malformed.json())
    assert env.client.get(_url(OTHER)).json()[0]["status"] == "pending"


def test_unauthorized_project_is_404_identical_to_unknown(env):
    stranger = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
    unknown = _decide(env, str(uuid.uuid4()))
    listed = env.client.get(_url(stranger))
    decided = _decide(env, str(uuid.uuid4()), scope=stranger)
    assert listed.status_code == decided.status_code == unknown.status_code == 404
    assert _strip(listed.json()) == _strip(decided.json()) == _strip(unknown.json())


def test_malformed_hash_is_422(env):
    row = _add(env)
    for bad in ("abc", "A" * 64, "g" * 64, HASH_A + "0"):
        assert _decide(env, row.id, sha=bad).status_code == 422
    assert env.client.get(_url(suffix="?status=pending")).json()[0]["id"] == row.id


def test_args_json_returned_unchanged(env):
    row = dataclasses.replace(make_request(SCOPE), args_json=SCRIPT)
    asyncio.run(_repo(env).create(row))
    body = env.client.get(_url()).json()[0]
    assert body["args_json"] == SCRIPT


def test_extra_fields_and_bad_decision_rejected(env):
    row = _add(env)
    url = _url(suffix=f"/{row.id}/decision")
    assert env.client.post(url, json={"decision": "approve", "args_sha256": HASH_A, "x": 1}).status_code == 422
    assert env.client.post(url, json={"decision": "maybe", "args_sha256": HASH_A}).status_code == 422


def test_logs_never_contain_args_or_hash(env, caplog):
    row = dataclasses.replace(make_request(SCOPE), args_json=SCRIPT)
    asyncio.run(_repo(env).create(row))
    with caplog.at_level(logging.DEBUG):
        env.client.get(_url())
        _decide(env, row.id, sha=HASH_B)
        _decide(env, row.id)
        _decide(env, row.id)
    text = "\n".join(r.getMessage() + str(r.args) + str(r.__dict__.get("exc_text")) for r in caplog.records)
    assert "<script>" not in text and "alert(1)" not in text
    assert HASH_A not in text and HASH_B not in text


def test_storage_unavailable_without_uow(env):
    env.client.app.dependency_overrides[get_uow] = lambda: None
    assert env.client.get(_url()).json()["error"]["code"] == "storage_unavailable"
    resp = _decide(env, str(uuid.uuid4()))
    assert resp.status_code == 503
