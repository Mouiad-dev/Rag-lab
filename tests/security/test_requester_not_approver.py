"""Requester != approver with an audited per-project override (ADR-0030 D5, RD1)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api import deps
from rag_foundry_api.approvals import get_clock
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.approval_testing import HASH_A, make_request
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
FOREIGN = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
UNKNOWN = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class Env:
    actor = "alice"
    roles: frozenset[str] = frozenset({"admin"})


@pytest.fixture
def env(request):
    env = Env()
    env.uow = InMemoryUnitOfWorkFactory()
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id,), actor_id=env.actor, roles=env.roles
    )
    app.dependency_overrides[deps.get_uow] = lambda: env.uow
    app.dependency_overrides[get_clock] = lambda: lambda: T0
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


def _add(env, call_actor="alice"):
    row = make_request(SCOPE, call_actor=call_actor, requested_at=T0)
    asyncio.run(env.uow.approvals.create(row))
    return row


def _decide(env, row, decision="approve"):
    url = f"/api/v1/projects/{SCOPE.project_id}/approvals/{row.id}/decision"
    return env.client.post(url, json={"decision": decision, "args_sha256": HASH_A})


def _policy_url(scope=SCOPE):
    return f"/api/v1/projects/{scope.project_id}/approval-policy"


def _stored(env, row):
    return asyncio.run(env.uow.approvals.get(SCOPE, row.id))


def test_default_policy_refuses_self_approve_and_reject(env):
    row = _add(env)
    for decision in ("approve", "reject"):
        response = _decide(env, row, decision)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "approval_self_decision"
        stored = _stored(env, row)
        assert (stored.status, stored.decided_by, stored.decided_at) == ("pending", None, None)


def test_conflict_body_has_no_args(env):
    row = _add(env)
    text = _decide(env, row).text
    assert row.args_json not in text and row.args_sha256 not in text and "send_mail" not in text


def test_default_policy_reads_false(env):
    assert env.client.get(_policy_url()).json() == {"allow_self_approval": False}


def test_non_admin_put_is_403_and_writes_nothing(env):
    env.roles = frozenset({"member"})
    response = env.client.put(_policy_url(), json={"allow_self_approval": True})
    assert response.status_code == 403 and response.json()["error"]["code"] == "admin_required"
    assert asyncio.run(env.uow.auth_policies.get(SCOPE)) is None
    assert asyncio.run(env.uow.auth_audit.list(SCOPE.tenant_id)) == []


def test_admin_enables_policy_with_audit_then_self_decision_is_flagged(env):
    row = _add(env)
    response = env.client.put(_policy_url(), json={"allow_self_approval": True})
    assert response.status_code == 200 and response.json() == {"allow_self_approval": True}
    assert env.client.get(_policy_url()).json() == {"allow_self_approval": True}
    audit = asyncio.run(env.uow.auth_audit.list(SCOPE.tenant_id))
    assert [(e.action, e.actor, e.project_id, e.allow_self_approval) for e in audit] == [
        ("self_approval_policy_set", "alice", SCOPE.project_id, True)
    ]
    decided = _decide(env, row)
    assert decided.status_code == 200
    body = decided.json()
    assert (body["status"], body["decided_by"], body["self_decided"]) == ("approved", "alice", True)
    listed = env.client.get(f"/api/v1/projects/{SCOPE.project_id}/approvals").json()
    assert listed[0]["self_decided"] is True


def test_policy_can_be_switched_back_and_is_audited(env):
    env.client.put(_policy_url(), json={"allow_self_approval": True})
    env.client.put(_policy_url(), json={"allow_self_approval": False})
    audit = asyncio.run(env.uow.auth_audit.list(SCOPE.tenant_id))
    assert sorted(e.allow_self_approval for e in audit) == [False, True]
    row = _add(env)
    assert _decide(env, row).status_code == 409


def test_other_actor_is_not_self_decided(env):
    row = _add(env, call_actor="bob")
    body = _decide(env, row).json()
    assert (body["decided_by"], body["self_decided"]) == ("alice", False)


def test_pending_row_is_not_self_decided(env):
    _add(env)
    listed = env.client.get(f"/api/v1/projects/{SCOPE.project_id}/approvals").json()
    assert listed[0]["self_decided"] is False


def test_foreign_project_policy_is_identical_404(env):
    for roles in (frozenset({"admin"}), frozenset({"member"}), frozenset()):
        env.roles = roles
        for method, kwargs in (("get", {}), ("put", {"json": {"allow_self_approval": True}})):
            foreign = getattr(env.client, method)(_policy_url(FOREIGN), **kwargs)
            unknown = getattr(env.client, method)(_policy_url(UNKNOWN), **kwargs)
            assert foreign.status_code == unknown.status_code == 404
            fb, ub = foreign.json(), unknown.json()
            for body in (fb, ub):
                body["error"].pop("request_id", None)
            assert fb == ub
    assert asyncio.run(env.uow.auth_audit.list(SCOPE.tenant_id)) == []


def test_dev_mode_follows_the_policy(env):
    env.actor, env.roles = "local-dev", frozenset({"admin"})
    row = _add(env, call_actor="local-dev")
    assert _decide(env, row).status_code == 409
