"""Tenant/project isolation matrix over every API route (P10.1-02).

Offline. The attacker owns only ``p-own``; every service dependency is replaced by a trap that
fails the test if it is touched before the scope check. Scope comes only from ``AuthContext``.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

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

from tests.security.inventory import is_security

ROOT = Path(__file__).resolve().parents[2]
OPENAPI = ROOT / "apps" / "api" / "openapi.json"
MATRIX = json.loads((ROOT / "tests" / "security" / "tenant_routes.json").read_text(encoding="utf-8"))
ROUTES = MATRIX["routes"]
ATTACKER = AuthContext(tenant_id="t-attacker", project_ids=("p-own",), actor_id="a")
VICTIM, UNKNOWN = "p-victim", "p-none"
UUID_A, UUID_B = str(uuid.uuid4()), str(uuid.uuid4())
P = "/api/v1/projects/{project_id}"

TRAPPED = (
    deps.get_uow,
    deps.get_intake_service,
    deps.get_extraction_service,
    deps.get_job_queue,
    deps.get_scout_store,
    deps.get_run_hub,
    deps.get_run_service,
    deps.get_indexing,
    deps.get_playground,
    deps.get_anchor_service,
    deps.get_page_sets,
    deps.get_chunking_registry,
)

SPEC = {
    "schema_version": 1,
    "index_version_id": UUID_A,
    "retriever": {"technique_id": "R02", "config": {}},
}
BODIES: dict[tuple[str, str], dict] = {
    ("POST", P + "/anchors:resolve"): {
        "anchors": [
            {
                "anchor_id": "a1",
                "block_id": "b1",
                "precision": "unavailable",
                "source": {
                    "provider_namespace": "ns",
                    "document_id": "d",
                    "document_version_id": "v",
                    "extraction_view_id": "e",
                },
            }
        ]
    },
    ("POST", P + "/anchors:regions"): {
        "anchors": [
            {
                "anchor_id": "a1",
                "block_id": "b1",
                "precision": "unavailable",
                "source": {
                    "provider_namespace": "ns",
                    "document_id": "d",
                    "document_version_id": "v",
                    "extraction_view_id": "e",
                },
            }
        ]
    },
    ("POST", P + "/approvals/{approval_id}/decision"): {"decision": "approve", "args_sha256": "a" * 64},
    ("PUT", P + "/approval-policy"): {"allow_self_approval": True},
    ("POST", P + "/chunking:preview"): {
        "view_id": UUID_A,
        "strategies": [{"label": "x", "technique_id": "C01", "config": {}}],
    },
    ("POST", P + "/pipelines"): {"name": "n", "spec": SPEC},
    ("PUT", P + "/pipelines/{pipeline_id}"): {"name": "n", "spec": SPEC, "expected_revision": 1},
    ("POST", P + "/pipelines:validate"): SPEC,
    ("POST", P + "/retrieval:preview"): {"pipeline": SPEC, "query": "q"},
    ("POST", P + "/runs"): {"question": "q"},
    ("POST", P + "/runs:stream"): {"question": "q"},
    ("POST", P + "/runs:estimate"): {"question": "q"},
    ("POST", P + "/accuracy/tests:estimate"): {"dataset_id": "test-set", "index_version_id": UUID_A},
    ("POST", P + "/accuracy/tests"): {
        "dataset_id": "test-set",
        "index_version_id": UUID_A,
        "confirmed_total_max_usd": "0",
    },
    ("POST", P + "/scout/proposals/{proposal_id}/decision"): {"decision": "defer"},
    ("POST", P + "/scout/runs:run-now"): {"dry_run": True},
    ("PUT", P + "/controls/{control_id}"): {"target": "me", "value": True},
}
MULTIPART = {
    ("POST", P + "/documents"),
    ("POST", P + "/documents/{document_id}/versions"),
}


class _Trap:
    """Fails on any call, await, iteration or indexing.

    Plain attribute access returns a callable that fails when used: Python evaluates
    ``service.method`` before the arguments of ``service.method(auth.scope_for(...))``, so failing on the
    bare attribute would flag a scope check that does run first.
    """

    @staticmethod
    def _boom(*_args, **_kwargs):
        raise AssertionError("service used before scope check")

    def __getattr__(self, name):
        return self._boom

    def __call__(self, *args, **kwargs):
        return self._boom()

    __getitem__ = __iter__ = __aenter__ = __enter__ = __await__ = __len__ = _boom


def _app():
    app = create_app(Settings(environment="test"))
    app.dependency_overrides[get_auth_context] = lambda: ATTACKER
    # get_container stays absent (None): the real flag/profile deps read it, every service dep is trapped.
    app.dependency_overrides[deps.get_container] = lambda: None
    for dep in TRAPPED:
        app.dependency_overrides[dep] = lambda: _Trap()
    return app


@pytest.fixture
def client():
    return TestClient(_app())


def _strip(response) -> dict:
    body = response.json()
    body["error"] = {k: v for k, v in body["error"].items() if k != "request_id"}
    return body


def _url(path: str, project: str) -> str:
    return path.format(
        project_id=project,
        document_id=UUID_A,
        version_id=UUID_B,
        approval_id=UUID_A,
        experiment_id=UUID_A,
        job_id=UUID_A,
        pipeline_id=UUID_A,
        revision=1,
        run_id=UUID_A,
        proposal_id=UUID_A,
        view_id=UUID_A,
        index_version_id=UUID_A,
        control_id="paid_models",
        page_index=0,
    )


def _assert_identical_404(victim, unknown) -> None:
    assert victim.status_code == unknown.status_code == 404, (victim.status_code, unknown.status_code)
    assert _strip(victim) == _strip(unknown)


def _ids(entries):
    return [f"{e['method']} {e['path']}" for e in entries]


GENERIC = [e for e in ROUTES if e["check"] == "generic_get"]
WRITES = [e for e in ROUTES if e["check"] == "write_body"]


def test_matrix_covers_every_route():
    paths = json.loads(OPENAPI.read_text(encoding="utf-8"))["paths"]
    spec = {(m.upper(), p) for p, ops in paths.items() for m in ops if p != "/health"}
    matrix = {(e["method"], e["path"]) for e in ROUTES}
    assert len(matrix) == len(ROUTES), "duplicate matrix entries"
    assert spec == matrix, {"missing": sorted(spec - matrix), "extra": sorted(matrix - spec)}


def test_evidence_nodeids_exist_and_are_security():
    for entry in ROUTES:
        for nodeid in entry["evidence"]:
            file, _, name = nodeid.partition("::")
            text = (ROOT / file).read_text(encoding="utf-8")
            assert f"def {name}(" in text, nodeid
            assert is_security(file, name), nodeid


@pytest.mark.parametrize("entry", GENERIC, ids=_ids(GENERIC))
def test_generic_get_other_project_is_identical_404(client, entry):
    _assert_identical_404(*[client.get(_url(entry["path"], p)) for p in (VICTIM, UNKNOWN)])


def _send(client, entry, project):
    key = (entry["method"], entry["path"])
    url = _url(entry["path"], project)
    if key in MULTIPART:
        return client.post(url, files={"file": ("a.txt", b"hello", "text/plain")})
    if key in BODIES:
        return client.request(entry["method"], url, json=BODIES[key])
    return client.request(entry["method"], url)


@pytest.mark.parametrize("entry", WRITES, ids=_ids(WRITES))
def test_write_route_other_project_is_identical_404(client, entry):
    if entry["gap"]:
        pytest.skip(entry["gap"])
    _assert_identical_404(*[_send(client, entry, p) for p in (VICTIM, UNKNOWN)])


async def _chunks(data: bytes):
    yield data


def test_document_version_of_other_tenant_is_404(tmp_path):
    victim = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
    repo = InMemoryDocumentRepository([victim])
    service = IntakeService(
        LocalObjectStore(tmp_path / "objects"), InMemoryUnitOfWorkFactory(documents=repo), max_bytes=1000
    )
    outcome = asyncio.run(service.ingest(victim, _chunks(b"secret"), media_type="text/plain", filename="a.txt"))
    app = _app()
    # Scope() requires UUID4 ids, and get_version builds one per authorized project.
    attacker = AuthContext(tenant_id=str(uuid.uuid4()), project_ids=(str(uuid.uuid4()),), actor_id="a")
    app.dependency_overrides[get_auth_context] = lambda: attacker
    app.dependency_overrides[deps.get_intake_service] = lambda: service
    client = TestClient(app)
    base = "/api/v1/documents/{}/versions/{}"
    seeded = client.get(base.format(outcome.document.id, outcome.version.id))
    unknown = client.get(base.format(uuid.uuid4(), uuid.uuid4()))
    _assert_identical_404(seeded, unknown)


def test_gaps_are_listed():
    gaps = [(e["method"], e["path"], e["gap"]) for e in ROUTES if e["gap"]]
    print(f"tenant route matrix gaps: {len(gaps)}")
    for gap in gaps:
        print("  gap:", *gap)
