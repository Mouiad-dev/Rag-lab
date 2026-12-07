"""Tech Scout review API coverage with an in-memory store and one optional SQL smoke test."""

import asyncio
import hashlib
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from rag_foundry_api.deps import get_scout_store
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain import LOCAL_DEV_SCOPE
from rag_foundry_domain.testing import make_scope
from rag_foundry_scout.memory import InMemoryScoutStore
from rag_foundry_scout.models import Claim, Proposal, ProposalDraft, ScoutReport, ScoutUsage
from rag_foundry_scout.ports import DecideOutcome
from rag_foundry_storage.sql.database import create_database
from rag_foundry_storage.sql.migrate import run_migrations
from rag_foundry_storage.sql.uow import ensure_local_scope
from rag_foundry_techniques.catalogue import TechniqueEntry

PROJECT = LOCAL_DEV_SCOPE.project_id
BASE = f"/api/v1/projects/{PROJECT}/scout"
ROOT = Path(__file__).resolve().parents[2]
_URL = os.environ.get("RAGF_TEST_DATABASE_URL")


def _report(run_id="run-1", started=None):
    started = started or datetime(2026, 1, 1, tzinfo=UTC)
    return ScoutReport(
        run_id=run_id,
        scope=LOCAL_DEV_SCOPE,
        dry_run=False,
        started_at=started,
        finished_at=started + timedelta(minutes=1),
        stop_reason="completed",
        counts={"proposals": 1},
        usage=ScoutUsage(),
    )


def _proposal(status="proposed", pid="SP-0123456789ab"):
    return Proposal(
        proposal_id=pid,
        scope=LOCAL_DEV_SCOPE,
        finding_id="finding-1",
        status=status,
        draft=ProposalDraft(
            id="DRAFT-1",
            name="<script>alert('title')</script>",
            category="retrieval",
            family="reranking",
            phase=8,
            roadmap_step="P8.5",
            legacy_milestone="",
            status="proposed",
            catalog_status="proposed",
            mechanism="rerank candidates",
            acceptance="improves ranking",
            requirements_note="",
            primary_source="https://example.com/first",
            date_added="2026-01-01",
            implementation_path=None,
            evidence_path=None,
            production_eligible=False,
        ),
        claims=(Claim(text="claim", source_url="https://example.com/first"),),
    )


async def _seed(store, proposals=None, runs=True):
    proposals = tuple(proposals) if proposals is not None else (_proposal(),)
    if runs:
        report = _report()
        await store.create_run(LOCAL_DEV_SCOPE, report.run_id)
        await store.finish_run(LOCAL_DEV_SCOPE, report.run_id, report, "# Scout report", (), tuple(proposals), {})
    else:
        for proposal in proposals:
            report = _report(run_id=f"run-{proposal.proposal_id}")
            await store.create_run(LOCAL_DEV_SCOPE, report.run_id)
            await store.finish_run(LOCAL_DEV_SCOPE, report.run_id, report, "", (), (proposal,), {})


def _body(response):
    """Error body without the per-request id, for identical-404 comparisons."""
    body = response.json()
    body["error"].pop("request_id", None)
    return body


def _client(store):
    app = create_app(Settings(environment="test", auth_mode="dev"))
    app.dependency_overrides[get_scout_store] = lambda: store
    return TestClient(app)


def _as_actor(client, actor_id):
    from rag_foundry_api.auth import AuthContext, get_auth_context

    client.app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=LOCAL_DEV_SCOPE.tenant_id, project_ids=(PROJECT,), actor_id=actor_id
    )


def _run(coro):
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        return runner.run(coro)


@pytest.fixture(autouse=True)
def catalogue_is_unchanged():
    path = ROOT / "config/techniques.json"
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    yield
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_scout_runs_and_proposals_are_listed_with_plain_title_and_scope():
    store = InMemoryScoutStore()
    _run(_seed(store))
    newer = _report("run-2", datetime(2026, 1, 2, tzinfo=UTC))
    _run(store.create_run(LOCAL_DEV_SCOPE, newer.run_id))
    _run(store.finish_run(LOCAL_DEV_SCOPE, newer.run_id, newer, "# Newer report", (), (), {}))
    client = _client(store)

    runs = client.get(f"{BASE}/runs")
    detail = client.get(f"{BASE}/runs/run-1")
    proposals = client.get(f"{BASE}/proposals?status=proposed")
    assert runs.status_code == detail.status_code == proposals.status_code == 200
    assert [run["run_id"] for run in runs.json()] == ["run-2", "run-1"]
    assert detail.json()["markdown"] == "# Scout report"
    title = proposals.json()[0]["draft"]["name"]
    assert title == "<script>alert('title')</script>"
    assert "&lt;script&gt;" not in proposals.text
    assert client.get(f"/api/v1/projects/{make_scope().project_id}/scout/runs").status_code == 404


def test_out_of_scope_project_and_missing_run_are_404():
    client = _client(InMemoryScoutStore())
    missing_project = client.get(f"/api/v1/projects/{make_scope().project_id}/scout/runs")
    missing_run = client.get(f"{BASE}/runs/no-such-run")
    assert missing_project.status_code == missing_run.status_code == 404
    assert _body(missing_project) == _body(missing_run)
    assert missing_project.json()["error"]["code"] == "not_found"


def test_other_project_is_404_on_every_route_and_changes_nothing():
    store = InMemoryScoutStore()
    _run(_seed(store))
    client = _client(store)
    other = f"/api/v1/projects/{make_scope().project_id}/scout"
    missing_here = _body(client.get(f"{BASE}/runs/no-such-run"))
    responses = [
        client.get(f"{other}/runs/run-1"),
        client.get(f"{other}/proposals"),
        client.post(f"{other}/proposals/SP-0123456789ab/decision", json={"decision": "accept"}),
        client.get(f"{other}/proposals/SP-0123456789ab/catalogue-patch"),
    ]
    for response in responses:
        assert response.status_code == 404
        assert _body(response) == missing_here
    assert [p.status for p in _run(store.list_proposals(LOCAL_DEV_SCOPE))] == ["proposed"]
    assert _run(store.decision_audit(LOCAL_DEV_SCOPE, "SP-0123456789ab")) is None


def test_patch_is_409_for_proposed_and_deferred():
    store = InMemoryScoutStore()
    _run(_seed(store, runs=False))
    client = _client(store)
    patch_url = f"{BASE}/proposals/SP-0123456789ab/catalogue-patch"
    proposed = client.get(patch_url)
    assert proposed.status_code == 409 and proposed.json()["error"]["code"] == "proposal_not_accepted"
    client.post(f"{BASE}/proposals/SP-0123456789ab/decision", json={"decision": "defer"})
    deferred = client.get(patch_url)
    assert deferred.status_code == 409 and deferred.json()["error"]["code"] == "proposal_not_accepted"


def test_accept_records_local_actor_and_patch_matches_catalogue_fields():
    store = InMemoryScoutStore()
    _run(_seed(store))
    client = _client(store)
    response = client.post(f"{BASE}/proposals/SP-0123456789ab/decision", json={"decision": "accept"})
    assert response.status_code == 200 and response.json()["status"] == "accepted"
    audit = _run(store.decision_audit(LOCAL_DEV_SCOPE, "SP-0123456789ab"))
    assert audit.actor == "local-dev" and audit.decision == "accepted"

    patch_response = client.get(f"{BASE}/proposals/SP-0123456789ab/catalogue-patch")
    assert patch_response.status_code == 200
    value = patch_response.json()[0]["value"]
    assert set(value) == set(TechniqueEntry.model_fields)
    assert value["id"] is None
    assert value["catalog_status"] == "accepted" and value["status"] == "planned"
    assert value["primary_source"] == "https://example.com/first"
    assert value["date_added"] == audit.decided_at.date().isoformat()


def test_reject_validation_decision_conflict_and_defer_then_accept():
    store = InMemoryScoutStore()
    _run(_seed(store, runs=False))
    client = _client(store)
    proposal_url = f"{BASE}/proposals/SP-0123456789ab/decision"
    assert client.post(proposal_url, json={"decision": "reject"}).status_code == 422
    assert client.post(proposal_url, json={"decision": "reject", "reason": "x" * 1001}).status_code == 422
    assert client.post(proposal_url, json={"decision": "accept", "unexpected": 1}).status_code == 422
    assert client.post(proposal_url, json={"decision": "reject", "reason": "duplicate"}).status_code == 200
    second = client.post(proposal_url, json={"decision": "accept"})
    assert second.status_code == 409 and second.json()["error"]["code"] == "proposal_already_decided"
    assert client.get(f"{BASE}/proposals/SP-0123456789ab/catalogue-patch").status_code == 409

    deferred = _proposal(pid="SP-abcdef012345")
    _run(_seed(store, (deferred,), runs=False))
    defer_url = f"{BASE}/proposals/SP-abcdef012345/decision"
    assert client.post(defer_url, json={"decision": "defer"}).json()["status"] == "deferred"
    assert client.post(defer_url, json={"decision": "accept"}).json()["status"] == "accepted"


def test_lost_race_maps_to_conflict():
    class LostRaceStore(InMemoryScoutStore):
        async def decide(self, *args, **kwargs):
            return DecideOutcome.LOST_RACE

    store = LostRaceStore()
    _run(_seed(store, runs=False))
    response = _client(store).post(f"{BASE}/proposals/SP-0123456789ab/decision", json={"decision": "accept"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "proposal_decision_conflict"


def test_runs_limit_is_capped_by_validation_and_catalogue_file_is_unchanged():
    catalogue = ROOT / "config/techniques.json"
    before = hashlib.sha256(catalogue.read_bytes()).hexdigest()
    store = InMemoryScoutStore()
    _run(_seed(store))
    client = _client(store)
    assert client.get(f"{BASE}/runs?limit=51").status_code == 422
    newer = _report("run-2", datetime(2026, 1, 2, tzinfo=UTC))
    _run(store.create_run(LOCAL_DEV_SCOPE, newer.run_id))
    _run(store.finish_run(LOCAL_DEV_SCOPE, newer.run_id, newer, "", (), (), {}))
    assert len(client.get(f"{BASE}/runs").json()) == 2
    limited = client.get(f"{BASE}/runs?limit=1")
    assert limited.status_code == 200 and [run["run_id"] for run in limited.json()] == ["run-2"]
    client.get(f"{BASE}/runs")
    client.get(f"{BASE}/proposals")
    client.post(f"{BASE}/proposals/SP-0123456789ab/decision", json={"decision": "defer"})
    assert hashlib.sha256(catalogue.read_bytes()).hexdigest() == before


PID = "SP-0123456789ab"
DECISION_URL = f"{BASE}/proposals/{PID}/decision"


def test_accept_exposes_reviewer_through_decision_route():
    store = InMemoryScoutStore()
    _run(_seed(store))
    client = _client(store)
    _as_actor(client, "reviewer-a")
    assert client.post(DECISION_URL, json={"decision": "accept"}).json()["status"] == "accepted"
    listed = client.get(f"{BASE}/proposals?status=accepted").json()
    assert [p["proposal_id"] for p in listed] == [PID]
    view = client.get(DECISION_URL)
    assert view.status_code == 200
    assert view.json()["actor"] == "reviewer-a" and view.json()["decision"] == "accepted"


@pytest.mark.parametrize("field", ["actor", "reviewer", "decided_by"])
def test_reviewer_is_never_taken_from_body(field):
    store = InMemoryScoutStore()
    _run(_seed(store))
    client = _client(store)
    response = client.post(DECISION_URL, json={"decision": "accept", field: "mallory"})
    assert response.status_code == 422
    assert _run(store.decision_audit(LOCAL_DEV_SCOPE, PID)) is None


def test_identical_replay_is_200_without_write_and_other_cases_are_409():
    store = InMemoryScoutStore()
    _run(_seed(store))
    client = _client(store)
    _as_actor(client, "reviewer-a")
    first = client.post(DECISION_URL, json={"decision": "accept", "reason": "ok"})
    audit = _run(store.decision_audit(LOCAL_DEV_SCOPE, PID))
    replay = client.post(DECISION_URL, json={"decision": "accept", "reason": "other"})
    assert first.status_code == replay.status_code == 200 and replay.json()["status"] == "accepted"
    assert _run(store.decision_audit(LOCAL_DEV_SCOPE, PID)) == audit
    assert client.get(DECISION_URL).json()["decided_at"] == audit.decided_at.isoformat().replace("+00:00", "Z")

    opposite = client.post(DECISION_URL, json={"decision": "reject", "reason": "no"})
    assert opposite.status_code == 409 and opposite.json()["error"]["code"] == "proposal_already_decided"
    _as_actor(client, "reviewer-b")
    other = client.post(DECISION_URL, json={"decision": "accept"})
    assert other.status_code == 409 and other.json()["error"]["code"] == "proposal_already_decided"
    assert _run(store.decision_audit(LOCAL_DEV_SCOPE, PID)) == audit


def test_concurrent_accept_and_reject_yield_one_winner_and_one_audit():
    import httpx

    store = InMemoryScoutStore()
    _run(_seed(store))
    app = create_app(Settings(environment="test", auth_mode="dev"))
    app.dependency_overrides[get_scout_store] = lambda: store

    async def go():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await asyncio.gather(
                client.post(DECISION_URL, json={"decision": "accept"}),
                client.post(DECISION_URL, json={"decision": "reject", "reason": "no"}),
            )

    responses = _run(go())
    assert sorted(r.status_code for r in responses) == [200, 409]
    final = _run(store.list_proposals(LOCAL_DEV_SCOPE))[0].status
    assert final in {"accepted", "rejected"}
    assert _run(store.decision_audit(LOCAL_DEV_SCOPE, PID)).decision == final


def test_decision_route_other_project_is_404_and_changes_nothing():
    store = InMemoryScoutStore()
    _run(_seed(store))
    client = _client(store)
    other = f"/api/v1/projects/{make_scope().project_id}/scout/proposals/{PID}/decision"
    expected = _body(client.get(f"{BASE}/runs/no-such-run"))
    for response in (client.get(other), client.post(other, json={"decision": "accept"})):
        assert response.status_code == 404 and _body(response) == expected
    assert _run(store.list_proposals(LOCAL_DEV_SCOPE))[0].status == "proposed"
    assert _run(store.decision_audit(LOCAL_DEV_SCOPE, PID)) is None
    unknown = client.get(f"{BASE}/proposals/SP-ffffffffffff/decision")
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "not_found"


def test_decision_route_not_decided_and_deferred_record():
    store = InMemoryScoutStore()
    _run(_seed(store))
    client = _client(store)
    missing = client.get(DECISION_URL)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "proposal_not_decided"
    client.post(DECISION_URL, json={"decision": "defer", "reason": "later"})
    view = client.get(DECISION_URL).json()
    assert view["decision"] == "deferred" and view["reason"] == "later" and view["actor"] == "local-dev"


@pytest.mark.db
@pytest.mark.skipif(not _URL, reason="RAGF_TEST_DATABASE_URL is not set")
def test_sql_scout_store_runs_after_fresh_migration():
    from rag_foundry_storage.sql.scout_store import SqlScoutStore

    assert _URL
    url = SecretStr(_URL)
    run_migrations(url, "upgrade", "head")
    db = create_database(url)
    try:
        _run(ensure_local_scope(db.uow, LOCAL_DEV_SCOPE))
        store = SqlScoutStore(db)
        assert isinstance(_run(store.list_runs(LOCAL_DEV_SCOPE)), tuple)
        assert isinstance(_run(store.list_proposals(LOCAL_DEV_SCOPE)), tuple)
    finally:
        _run(db.dispose())


# --- POST runs:run-now (P10.6-04) ---------------------------------------------------------------
RUN_NOW = f"{BASE}/runs:run-now"


class _ScoutStub:
    from rag_foundry_scout.job import ScoutRunPayload as payload_model

    needs_sandbox = None

    async def run(self, ctx, payload):  # pragma: no cover - never claimed in these tests
        return None


class _AllowScope:
    async def check(self, scope):
        return None


def _run_now_client(*, roles=frozenset({"admin"}), scout_config=True, temporal=False, queue=True, auth=True):
    from rag_foundry_api.auth import AuthContext, get_auth_context
    from rag_foundry_api.deps import get_job_queue
    from rag_foundry_jobs.registry import JobRegistry
    from rag_foundry_worker.jobs.memory import InMemoryJobEngine

    registry = JobRegistry()
    registry.register("scout.run", _ScoutStub())
    engine = InMemoryJobEngine(registry, _AllowScope(), lambda: datetime.now(UTC))
    settings = Settings(
        environment="test",
        auth_mode="dev" if auth else "tokens",
        job_engine="temporal" if temporal else "postgres",
        scout_config_path=Path("config/scout.json") if scout_config else None,
    )
    app = create_app(settings)
    app.dependency_overrides[get_job_queue] = lambda: engine if queue else None
    if auth:
        app.dependency_overrides[get_auth_context] = lambda: AuthContext(
            tenant_id=LOCAL_DEV_SCOPE.tenant_id,
            project_ids=(PROJECT,),
            actor_id="admin-a",
            roles=roles,
        )
    return TestClient(app), engine


def test_run_now_validation_runs_before_role_and_scope_checks():
    client, engine = _run_now_client(roles=frozenset())
    other = f"/api/v1/projects/{make_scope().project_id}/scout/runs:run-now"
    for body in ({}, {"dry_run": True, "max_usd": 99}, {"dry_run": "yes"}, {"dry_run": True, "scope": "x"}):
        assert client.post(RUN_NOW, json=body).status_code == 422
        assert client.post(other, json=body).status_code == 422
    assert not engine.store.records


def test_run_now_enqueues_for_caller_scope_and_repeat_returns_same_job():
    client, engine = _run_now_client()
    first = client.post(RUN_NOW, json={"dry_run": True})
    assert first.status_code == 202 and first.json()["status"] == "queued"
    spec = engine.store.specs[first.json()["job_id"]]
    assert spec.scope == LOCAL_DEV_SCOPE and spec.job_type == "scout.run" and spec.payload == {"dry_run": True}
    assert "admin-a" not in spec.model_dump_json()
    again = client.post(RUN_NOW, json={"dry_run": True})
    assert again.status_code == 202 and again.json()["job_id"] == first.json()["job_id"]
    live = client.post(RUN_NOW, json={"dry_run": False})
    assert live.status_code == 202 and live.json()["job_id"] != first.json()["job_id"]
    assert len(engine.store.records) == 2


def test_run_now_foreign_project_is_identical_404_and_enqueues_nothing():
    client, engine = _run_now_client()
    other = f"/api/v1/projects/{make_scope().project_id}/scout/runs:run-now"
    response = client.post(other, json={"dry_run": True})
    assert response.status_code == 404
    assert _body(response) == _body(client.get(other.replace("runs:run-now", "runs")))
    assert not engine.store.records


def test_run_now_non_admin_is_403_and_enqueues_nothing():
    client, engine = _run_now_client(roles=frozenset({"viewer"}))
    response = client.post(RUN_NOW, json={"dry_run": True})
    assert response.status_code == 403 and response.json()["error"]["code"] == "admin_required"
    assert not engine.store.records


def test_run_now_requires_authentication():
    client, engine = _run_now_client(auth=False)
    assert client.post(RUN_NOW, json={"dry_run": True}).status_code == 401
    assert not engine.store.records


def test_run_now_unavailable_engine_config_and_queue_are_503():
    client, _ = _run_now_client(temporal=True)
    response = client.post(RUN_NOW, json={"dry_run": True})
    assert response.status_code == 503 and response.json()["error"]["code"] == "engine_unavailable"
    client, _ = _run_now_client(scout_config=False)
    response = client.post(RUN_NOW, json={"dry_run": True})
    assert response.status_code == 503 and response.json()["error"]["code"] == "scout_not_configured"
    client, _ = _run_now_client(queue=False)
    response = client.post(RUN_NOW, json={"dry_run": True})
    assert response.status_code == 503 and response.json()["error"]["code"] == "storage_unavailable"
