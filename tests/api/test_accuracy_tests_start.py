from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_job_queue, get_uow
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.indexing import IndexState
from rag_foundry_evaluation.dataset import EvalDataset, dataset_sha256, dump_dataset
from rag_foundry_evaluation.test_sets import TestSetStore
from rag_foundry_jobs.experiment_run import EXPERIMENT_RUN_JOB_TYPE, experiment_run_idempotency_key
from rag_foundry_jobs.models import JobRecord, JobStatus
from rag_foundry_jobs.ports import JobError
from rag_foundry_providers.adapters.ollama import ollama_embedding_profile

TENANT = str(uuid.uuid4())
SCOPE = Scope(tenant_id=TENANT, project_id=str(uuid.uuid4()))
OTHER_PROJECT = str(uuid.uuid4())
VERSION = "index-v1"
NOW = datetime(2026, 12, 20, tzinfo=UTC)


def _dataset() -> EvalDataset:
    return EvalDataset.model_validate(
        {
            "format": "rag-foundry.eval-dataset",
            "format_version": "1",
            "dataset_id": "set-a",
            "dataset_version": "1",
            "description": "start route fixture",
            "documents": [{"doc_key": "doc-a", "text_sha256": "a" * 64, "length": 4}],
            "cases": [
                {
                    "case_id": "case-a",
                    "question": "Where is the document?",
                    "language": "en",
                    "split": "dev",
                    "answerable": False,
                    "relevant": [],
                }
            ],
        }
    )


class _Unit:
    indexes = None
    controls = None
    run_usage = None

    def __init__(self, profile_id):
        self.indexes = self
        self.controls = self
        self.run_usage = self
        self.profile_id = profile_id

    async def get_index_version(self, scope, index_version_id):
        if scope != SCOPE or index_version_id != VERSION:
            from rag_foundry_domain import NotFoundError

            raise NotFoundError()
        return type("Version", (), {"state": IndexState.READY, "embedding_profile_id": self.profile_id})()

    async def project_values(self, _scope):
        return ()

    async def user_values(self, _scope, _actor):
        return ()

    async def cap_spent(self, _scope, *, since):
        return Decimal("0")


class _Jobs:
    def __init__(self):
        self.specs = []
        self.ids = {}
        self.payloads = {}
        self.status = {}

    async def enqueue(self, spec):
        """Like the SQL store: a known key returns the stored job, or a conflict when the payload differs."""
        self.specs.append(spec)
        if self.payloads.setdefault(spec.idempotency_key, spec.payload) != spec.payload:
            raise JobError("idempotency_conflict", retryable=False)
        job_id = self.ids.setdefault(spec.idempotency_key, str(uuid.uuid4()))
        return JobRecord(
            job_id=job_id,
            run_id=job_id,
            status=self.status.get(job_id, JobStatus.QUEUED),
            attempt=0,
            scope=spec.scope,
            created_at=NOW,
            updated_at=NOW,
            run_at=spec.run_at,
        )


@pytest.fixture
def env(tmp_path, request):
    profile = ollama_embedding_profile()
    dataset = _dataset()
    root = tmp_path / "test-sets"
    path = root / TENANT / SCOPE.project_id / "set.json"
    path.parent.mkdir(parents=True)
    path.write_text(dump_dataset(dataset), encoding="utf-8")
    unit = _Unit(profile.id)

    @asynccontextmanager
    async def uow(*, read_only=False):
        yield unit

    jobs = _Jobs()
    app = create_app(Settings(environment="test"))
    app.state.test_set_store = TestSetStore(root)
    app.state.test_run_embedding_profile = profile
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=TENANT,
        project_ids=(SCOPE.project_id,),
        actor_id="admin-1",
        roles=frozenset({"admin"}),
    )
    app.dependency_overrides[get_uow] = lambda: uow
    app.dependency_overrides[get_job_queue] = lambda: jobs
    client = TestClient(app)
    client.__enter__()
    request.addfinalizer(lambda: client.__exit__(None, None, None))
    return type("Env", (), {"client": client, "jobs": jobs, "profile": profile, "app": app, "dataset": dataset})()


def _url(project=SCOPE.project_id):
    return f"/api/v1/projects/{project}/accuracy/tests"


def _body(confirmed="0"):
    return {"dataset_id": "set-a", "index_version_id": VERSION, "confirmed_total_max_usd": confirmed}


def test_admin_starts_with_confirmed_estimate_and_payload_values(env):
    response = env.client.post(_url(), json=_body("0.00"))
    assert response.status_code == 202, response.text
    (spec,) = env.jobs.specs
    sha = dataset_sha256(env.dataset)
    assert spec.job_type == EXPERIMENT_RUN_JOB_TYPE
    assert spec.scope == SCOPE
    assert spec.payload == {
        "dataset_id": "set-a",
        "dataset_version": "1",
        "dataset_sha256": sha,
        "index_version_id": VERSION,
        "technique_id": "R02",
        "technique_config": {},
        "requested_by": "admin-1",
    }
    assert spec.idempotency_key == experiment_run_idempotency_key(sha, VERSION, "R02", "admin-1", 0)


@pytest.mark.parametrize("confirmation", ["0.01", None])
def test_stale_or_missing_confirmation_is_409_and_does_not_enqueue(env, confirmation):
    body = _body(confirmation)
    if confirmation is None:
        body.pop("confirmed_total_max_usd")
    response = env.client.post(_url(), json=body)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "estimate_changed"
    assert env.jobs.specs == []


def test_nonlocal_profile_is_blocked_before_enqueue(env):
    env.app.state.test_run_embedding_profile = env.profile.model_copy(
        update={"capabilities": env.profile.capabilities.model_copy(update={"local": False})}
    )
    response = env.client.post(_url(), json=_body())
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "paid_calls_off"
    assert env.jobs.specs == []


def test_same_request_uses_same_idempotency_key_and_returns_202_twice(env):
    first = env.client.post(_url(), json=_body())
    second = env.client.post(_url(), json=_body())
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    assert env.jobs.specs[0].idempotency_key == env.jobs.specs[1].idempotency_key


@pytest.mark.parametrize("ended", [JobStatus.FAILED, JobStatus.CANCELLED])
def test_a_test_that_failed_or_was_cancelled_starts_again_and_a_double_click_stays_one_job(env, ended):
    first = env.client.post(_url(), json=_body()).json()["job_id"]
    env.jobs.status[first] = ended
    second = env.client.post(_url(), json=_body())
    third = env.client.post(_url(), json=_body())
    assert second.status_code == third.status_code == 202
    assert second.json()["job_id"] == third.json()["job_id"] != first
    assert second.json()["status"] == "queued"
    env.jobs.status[second.json()["job_id"]] = ended
    assert env.client.post(_url(), json=_body()).json()["job_id"] not in {first, second.json()["job_id"]}


@pytest.mark.parametrize("status", [JobStatus.RUNNING, JobStatus.RETRY_WAIT, JobStatus.SUCCEEDED])
def test_an_active_or_succeeded_test_returns_the_same_job(env, status):
    first = env.client.post(_url(), json=_body()).json()["job_id"]
    env.jobs.status[first] = status
    again = env.client.post(_url(), json=_body())
    assert again.json() == {**again.json(), "job_id": first, "status": status.value}
    assert len(env.jobs.ids) == 1


def test_another_admin_can_run_a_test_that_failed_for_the_first(env):
    first = env.client.post(_url(), json=_body()).json()["job_id"]
    env.jobs.status[first] = JobStatus.FAILED
    env.app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=TENANT, project_ids=(SCOPE.project_id,), actor_id="admin-2", roles=frozenset({"admin"})
    )
    response = env.client.post(_url(), json=_body())
    assert response.status_code == 202, response.text
    assert response.json()["job_id"] != first
    assert env.jobs.specs[-1].payload["requested_by"] == "admin-2"


def test_member_is_forbidden_without_enqueue(env):
    env.app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        tenant_id=TENANT,
        project_ids=(SCOPE.project_id,),
        actor_id="member-1",
        roles=frozenset({"member"}),
    )
    response = env.client.post(_url(), json=_body())
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    assert env.jobs.specs == []


def test_cross_project_isolation(env):
    response = env.client.post(_url(OTHER_PROJECT), json=_body())
    assert response.status_code == 404
    assert env.jobs.specs == []


def test_engine_off_is_503_without_enqueue(env):
    env.app.state.settings = Settings(environment="test", job_engine="temporal")
    response = env.client.post(_url(), json=_body())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "engine_unavailable"
    assert env.jobs.specs == []
