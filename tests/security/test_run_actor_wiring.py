"""The authenticated actor reaches API runs and gated tool calls (ADR-0030 D5, RD7; P10.6-01)."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api import deps
from rag_foundry_api.approvals import get_clock
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.main import create_app
from rag_foundry_api.run_hub import RunHub
from rag_foundry_contracts.runs import RunRequest
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import RunError
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_tools.tooling import FunctionToolSource, ToolDescriptor, approving, schema_sha256

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
RUNS = f"/api/v1/projects/{SCOPE.project_id}/runs"
BODY = {"question": "Q", "technique_id": "R01"}
SCHEMA = {
    "type": "object",
    "properties": {"to": {"type": "string", "maxLength": 40}},
    "required": ["to"],
    "additionalProperties": False,
}


def _write_tool():
    return ToolDescriptor(
        name="send",
        description="Operator tool",
        input_schema=SCHEMA,
        input_schema_sha256=schema_sha256(SCHEMA),
        read_only=False,
        timeout_s=2,
        max_result_chars=256,
    )


async def _send(_scope, _actor, _args):
    return "sent"


class Runner:
    """Hub and sync runner double: calls a write tool with the actor it received."""

    def __init__(self, uow):
        self.uow, self.actors, self.prechecks, self.active = uow, [], 0, 0

    async def precheck(self, scope, request, *, actor=None):
        self.prechecks += 1

    def reserve(self):
        self.active += 1
        runner = self

        class Slot:
            def release(self):
                runner.active -= 1

        return Slot()

    async def run(self, scope, request, *, sink=None, run_id=None, slot=None, actor=None):
        self.actors.append(actor)
        if slot is None:  # sync route: record the actor only
            raise RunError("stream_incomplete")
        try:
            gate = approving(
                lambda store: FunctionToolSource("src", scope, {"send": (_write_tool(), _send)}, store, lambda: T0),
                uow=self.uow,
                run_id=run_id,
                clock=lambda: T0,
            )
            await gate.call(scope, actor, "send", {"to": "bob"})
        finally:
            slot.release()
        raise RunError("stream_incomplete")


class Env:
    actor = "alice"
    roles = frozenset({"admin"})


@pytest.fixture
def env(request):
    env = Env()
    env.uow = InMemoryUnitOfWorkFactory()
    env.runner = Runner(env.uow)
    env.hub = RunHub(env.uow, env.runner, grace_s=60)
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=SCOPE.tenant_id, project_ids=(SCOPE.project_id,), actor_id=env.actor, roles=env.roles
    )
    app.dependency_overrides[deps.get_uow] = lambda: env.uow
    app.dependency_overrides[get_clock] = lambda: lambda: T0
    app.dependency_overrides[deps.get_run_hub] = lambda: env.hub
    app.dependency_overrides[deps.get_run_service] = lambda: env.runner
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))
    return env


def _approvals(env):
    async def read():
        async with env.uow(read_only=True) as uow:
            return await uow.approvals.list(SCOPE, now=T0)

    return asyncio.run(read())


def _start(env):
    reply = env.client.post(RUNS + ":stream", json=BODY)
    assert reply.status_code == 202
    run_id = reply.json()["run_id"]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        rows = _approvals(env)
        if rows:
            return run_id, rows[0]
        time.sleep(0.02)
    raise AssertionError("no approval request stored")


def _decide(env, row):
    url = f"/api/v1/projects/{SCOPE.project_id}/approvals/{row.id}/decision"
    return env.client.post(url, json={"decision": "approve", "args_sha256": row.args_sha256})


def _events(env, run_id):
    async def read():
        async with env.uow(read_only=True) as uow:
            return await uow.run_events.list_after(SCOPE, run_id, 0, 500)

    return asyncio.run(read())


def test_streamed_run_stores_request_with_actor_and_run_id(env):
    run_id, row = _start(env)
    assert (row.call_actor, row.run_id) == ("alice", run_id)


def test_requester_cannot_decide_but_other_actor_can(env):
    _, row = _start(env)
    reply = _decide(env, row)
    assert reply.status_code == 409 and reply.json()["error"]["code"] == "approval_self_decision"
    assert _approvals(env)[0].status == "pending"
    env.actor = "bob"
    ok = _decide(env, row)
    assert ok.status_code == 200 and ok.json()["self_decided"] is False


def test_policy_override_allows_self_decision(env):
    _, row = _start(env)
    url = f"/api/v1/projects/{SCOPE.project_id}/approval-policy"
    assert env.client.put(url, json={"allow_self_approval": True}).status_code == 200
    ok = _decide(env, row)
    assert ok.status_code == 200 and ok.json()["self_decided"] is True


def test_sync_run_passes_authenticated_actor(env):
    env.client.post(RUNS, json=BODY)
    assert env.runner.actors == ["alice"]


def test_actor_in_body_is_rejected_and_no_run_starts(env):
    for url in (RUNS, RUNS + ":stream"):
        reply = env.client.post(url, json={**BODY, "actor": "mallory"})
        assert reply.status_code == 422
    assert env.runner.actors == [] and env.runner.prechecks == 0


def test_hub_start_requires_actor_before_precheck_and_slot(env):
    request = RunRequest(**BODY)

    async def main():
        with pytest.raises(TypeError):
            await env.hub.start(SCOPE, request)
        for bad in ("", None, 7):
            with pytest.raises(ValueError):
                await env.hub.start(SCOPE, request, actor=bad)

    asyncio.run(main())
    assert env.runner.prechecks == 0 and env.runner.active == 0


def test_actor_not_in_logs_or_stored_events(env, caplog):
    env.actor = "zed-unique-actor-91"
    caplog.set_level(logging.DEBUG)
    run_id, row = _start(env)
    assert row.call_actor == "zed-unique-actor-91"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not any(e.type == "run_failed" for e in _events(env, run_id)):
        time.sleep(0.02)
    events = _events(env, run_id)
    assert any(e.type == "run_failed" for e in events)
    assert all("zed-unique-actor-91" not in e.data_json for e in events)
    assert all("zed-unique-actor-91" not in r.getMessage() for r in caplog.records)
    assert "zed-unique-actor-91" not in caplog.text
