"""Page set routes and `anchors:regions` (P9.2b-04): scope, headers, honest regions, no PDFium in the API."""

import ast
import dataclasses
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
import rag_foundry_api.page_sets as page_set_routes
from _pdf_fixtures import build_positioned_pdf
from fastapi.testclient import TestClient
from rag_foundry_api.auth import AuthContext, get_auth_context
from rag_foundry_api.deps import get_anchor_service, get_job_queue, get_page_sets
from rag_foundry_api.main import create_app
from rag_foundry_core.settings import Settings
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.testing import InMemoryDocumentRepository, InMemoryExtractionRepository
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_ingestion import IntakeService
from rag_foundry_ingestion.anchor_service import AnchorService
from rag_foundry_ingestion.extract import EXTRACTORS, ExtractionLimits
from rag_foundry_ingestion.extraction import ExtractionService
from rag_foundry_ingestion.page_sets import PageSetService
from rag_foundry_jobs.page_sets import PAGE_SET_JOB_TYPE
from rag_foundry_jobs.registry import JobRegistry
from rag_foundry_storage import LocalObjectStore
from rag_foundry_worker.jobs.memory import InMemoryJobEngine
from rag_foundry_worker.page_set_job import PageSetJobHandler

pytest.importorskip("pypdfium2")

SCOPE = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
OTHER_PROJECT = Scope(tenant_id=SCOPE.tenant_id, project_id=str(uuid.uuid4()))
OTHER_TENANT = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
PAGES = [[(72, 700, "alpha beta gamma")], [], [(72, 700, "delta epsilon")]]  # page 1 has no text


class Stream:
    def __init__(self, data):
        self.data = data

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        yield self.data


class AllowScope:
    async def check(self, scope):
        return None


class Env:
    pass


def _auth(scope: Scope) -> AuthContext:
    return AuthContext(tenant_id=scope.tenant_id, project_ids=(scope.project_id,), actor_id="test")


def _setup(tmp_path, request, *, temporal=False, build=True, media="application/pdf"):
    env = Env()
    store = LocalObjectStore(tmp_path)
    docs = InMemoryDocumentRepository((SCOPE, OTHER_PROJECT, OTHER_TENANT))
    views = InMemoryExtractionRepository(docs)
    uow = InMemoryUnitOfWorkFactory(documents=docs, extractions=views)
    intake = IntakeService(store, uow, max_bytes=1_000_000)
    extraction = ExtractionService(store, uow, extractors=EXTRACTORS, limits=ExtractionLimits())
    env.pages = PageSetService(store, uow)
    env.anchors = AnchorService(store, uow, provider_namespace="rag-foundry-local")
    registry = JobRegistry()
    registry.register(PAGE_SET_JOB_TYPE, PageSetJobHandler(lambda: env.pages))
    env.engine = InMemoryJobEngine(registry, AllowScope(), lambda: datetime.now(UTC))
    env.auth = _auth(SCOPE)
    app = create_app(Settings(environment="test", job_engine="temporal" if temporal else "postgres"))
    app.dependency_overrides[get_auth_context] = lambda: env.auth
    app.dependency_overrides[get_page_sets] = lambda: env.pages
    app.dependency_overrides[get_anchor_service] = lambda: env.anchors
    app.dependency_overrides[get_job_queue] = lambda: env.engine
    env.client = TestClient(app)
    env.client.__enter__()
    request.addfinalizer(lambda: env.client.__exit__(None, None, None))

    async def prepare():
        if media == "application/pdf":
            data, name = build_positioned_pdf(PAGES), "a.pdf"
        else:
            data, name = b"alpha beta gamma\n", "a.txt"
        out = await intake.ingest(SCOPE, Stream(data), media_type=media, filename=name)
        view = (await extraction.extract(SCOPE, out.document.id, out.version.id)).view
        if build:
            await env.pages.build(SCOPE, view.id)
        anchors = await env.anchors.anchors_for_span(SCOPE, view.id, 0, 5)
        return view, anchors[0]

    env.view, env.anchor = env.client.portal.call(prepare)
    return env


def _url(scope, suffix):
    return f"/api/v1/projects/{scope.project_id}{suffix}"


def _regions(env, anchors, scope=SCOPE):
    body = {"anchors": [a.model_dump(mode="json") for a in anchors]}
    return env.client.post(_url(scope, "/anchors:regions"), json=body)


def test_list_pages_and_image_headers(tmp_path, request):
    env = _setup(tmp_path, request)
    listed = env.client.get(_url(SCOPE, f"/views/{env.view.id}/pages"))
    assert listed.status_code == 200
    body = listed.json()
    assert body["page_count"] == 3
    assert [p["has_geometry"] for p in body["pages"]] == [True, False, True]
    assert all(p["width_px"] > 0 and p["height_px"] > 0 for p in body["pages"])
    image = env.client.get(_url(SCOPE, f"/views/{env.view.id}/pages/0/image"))
    assert image.status_code == 200
    assert image.content.startswith(b"\x89PNG")
    assert image.headers["content-type"] == "image/png"
    assert image.headers["x-content-type-options"] == "nosniff"
    assert image.headers["cache-control"] == "private, no-store"
    assert image.headers["content-security-policy"] == "default-src 'none'"


def test_page_index_bounds(tmp_path, request):
    env = _setup(tmp_path, request)
    base = _url(SCOPE, f"/views/{env.view.id}/pages")
    assert env.client.get(f"{base}/-1/image").status_code == 422
    assert env.client.get(f"{base}/3/image").status_code == 404
    assert env.client.get(f"{base}/2/image").status_code == 200


def test_no_page_set(tmp_path, request):
    env = _setup(tmp_path, request, build=False)
    listed = env.client.get(_url(SCOPE, f"/views/{env.view.id}/pages"))
    assert listed.status_code == 404 and listed.json()["error"]["code"] == "no_page_set"
    image = env.client.get(_url(SCOPE, f"/views/{env.view.id}/pages/0/image"))
    assert image.status_code == 404 and image.json()["error"]["code"] == "no_page_set"
    result = _regions(env, [env.anchor]).json()["results"][0]
    assert result["precision"] == "unavailable" and result["reason"] == "no_page_set"
    assert result["regions"] == [] and result["page_view"] is None


@pytest.mark.parametrize("other", [OTHER_PROJECT, OTHER_TENANT], ids=["other_project", "other_tenant"])
def test_other_scope_is_404_everywhere(tmp_path, request, other):
    env = _setup(tmp_path, request)
    env.auth = _auth(other)
    pages = f"/views/{env.view.id}/pages"
    for response in (
        env.client.get(_url(other, pages)),
        env.client.get(_url(other, f"{pages}/0/image")),
        env.client.post(_url(other, pages)),
    ):
        assert response.status_code == 404, response.text
        assert response.json()["error"]["code"] == "not_found"
    result = _regions(env, [env.anchor], other)
    assert result.status_code == 200
    item = result.json()["results"][0]
    assert item["precision"] == "unavailable" and item["reason"] == "not_found"
    assert item["regions"] == [] and item["page_view"] is None and item["page_index"] is None
    # a project the token does not own is the same 404
    env.auth = _auth(SCOPE)
    assert env.client.get(_url(other, pages)).status_code == 404
    assert env.client.post(_url(other, pages)).status_code == 404
    assert _regions(env, [env.anchor], other).status_code == 404


def test_exact_region_for_fixture_anchor(tmp_path, request):
    env = _setup(tmp_path, request)
    response = _regions(env, [env.anchor])
    assert response.status_code == 200
    result = response.json()["results"][0]
    assert result["anchor_id"] == env.anchor.anchor_id
    assert result["resolution_status"] == "exact"
    assert result["precision"] == "exact_region" and result["reason"] is None
    assert result["page_index"] == 0
    assert len(result["regions"]) == 1
    region = result["regions"][0]
    assert region["page_index"] == 0
    assert 0 <= region["x0"] < region["x1"] <= 1 and 0 <= region["y0"] < region["y1"] <= 1
    assert result["page_view"]["geometry_scheme"] == "pdf-charbox-v1"
    assert result["page_view"]["rotation"] == 0


def test_mismatched_anchor_has_no_regions(tmp_path, request):
    env = _setup(tmp_path, request)
    bad = env.anchor.model_copy(update={"exact": "zzzzz"})
    result = _regions(env, [bad, env.anchor]).json()["results"]
    assert result[0]["resolution_status"] == "mismatch"
    assert result[0]["precision"] == "unavailable" and result[0]["reason"] == "quote_mismatch"
    assert result[0]["regions"] == [] and result[0]["page_view"] is None
    assert result[1]["precision"] == "exact_region"


def test_text_view_is_not_pdf(tmp_path, request):
    env = _setup(tmp_path, request, build=False, media="text/plain")
    result = _regions(env, [env.anchor]).json()["results"][0]
    assert result["resolution_status"] == "exact"
    assert result["precision"] == "unavailable" and result["reason"] == "not_pdf"
    assert result["regions"] == []


def test_anchor_limit(tmp_path, request):
    env = _setup(tmp_path, request)
    assert _regions(env, [env.anchor] * 101).status_code == 422
    assert env.client.post(_url(SCOPE, "/anchors:regions"), json={"anchors": []}).status_code == 422


def test_enqueue_accepted(tmp_path, request):
    env = _setup(tmp_path, request, build=False)
    accepted = env.client.post(_url(SCOPE, f"/views/{env.view.id}/pages"))
    assert accepted.status_code == 202
    assert accepted.json()["job_id"]


def test_enqueue_refuses_non_pdf_view(tmp_path, request):
    env = _setup(tmp_path, request, media="text/plain", build=False)
    response = env.client.post(_url(SCOPE, f"/views/{env.view.id}/pages"))
    assert response.status_code == 422 and response.json()["error"]["code"] == "unsupported_media"
    jobs = env.client.portal.call(lambda: env.engine.list(SCOPE, limit=10, before=None))
    assert jobs == []


def test_geometry_of_another_block_is_page_mismatch(tmp_path, request, monkeypatch):
    env = _setup(tmp_path, request)
    real = env.pages.load_geometry_and_text

    async def other_block(scope, view_id, page_index):
        geom, text = await real(scope, view_id, page_index)
        return dataclasses.replace(geom, block_id="another-block"), text

    monkeypatch.setattr(env.pages, "load_geometry_and_text", other_block)
    result = _regions(env, [env.anchor]).json()["results"][0]
    assert result["precision"] == "page_only" and result["reason"] == "page_mismatch"
    assert result["page_index"] == 0 and result["regions"] == [] and result["page_view"] is None


def test_enqueue_unavailable_without_postgres_engine(tmp_path, request):
    env = _setup(tmp_path, request, temporal=True, build=False)
    response = env.client.post(_url(SCOPE, f"/views/{env.view.id}/pages"))
    assert response.status_code == 503 and response.json()["error"]["code"] == "engine_unavailable"


def test_image_and_regions_never_open_pdfium(tmp_path, request, monkeypatch):
    env = _setup(tmp_path, request)
    import pypdfium2
    from rag_foundry_ingestion.extract import pdf as pdf_mod

    def boom(*args, **kwargs):
        raise AssertionError("PDFium opened in the API process")

    monkeypatch.setattr(pypdfium2, "PdfDocument", boom)
    monkeypatch.setattr(pdf_mod.pdfium, "PdfDocument", boom)
    image = env.client.get(_url(SCOPE, f"/views/{env.view.id}/pages/0/image"))
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    result = _regions(env, [env.anchor]).json()["results"][0]
    assert result["precision"] == "exact_region"


def test_page_set_routes_import_no_pdfium_modules():
    # The process may load pypdfium2 through other API dependencies; this module itself must not reach for it.
    tree = ast.parse(Path(page_set_routes.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names.update(f"{node.module}.{a.name}" for a in node.names)
    banned = ("pypdfium2", "pdf_geometry", "page_images", "extract.pdf")
    assert not [n for n in names if any(b in n for b in banned)]
