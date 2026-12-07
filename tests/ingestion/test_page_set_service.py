import asyncio
import functools
import os

import pytest
from _pdf_fixtures import build_positioned_pdf
from rag_foundry_domain import NotFoundError, Scope
from rag_foundry_domain.errors import ExtractionError
from rag_foundry_domain.testing import InMemoryDocumentRepository, InMemoryExtractionRepository, make_scope
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
from rag_foundry_ingestion import IntakeService
from rag_foundry_ingestion.extract import EXTRACTORS, ExtractionLimits
from rag_foundry_ingestion.extraction import ExtractionService
from rag_foundry_ingestion.page_regions import PageGeometry
from rag_foundry_ingestion.page_sets import PageSetLimits, PageSetService
from rag_foundry_storage import LocalObjectStore

pytest.importorskip("pypdfium2")
import pypdfium2.version as pdfium_version  # noqa: E402


def sync(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))

    return wrapper


class Stream:
    def __init__(self, data):
        self.data = data

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        yield self.data


PAGES = [[(72, 700, "alpha beta gamma")], [], [(72, 700, "delta epsilon")]]  # page 1 has no text


class Env:
    pass


async def _setup(tmp_path, *, media="application/pdf", limits=None):
    env = Env()
    env.scope = make_scope()
    env.other_project = Scope(tenant_id=env.scope.tenant_id, project_id=make_scope().project_id)
    env.other_tenant = make_scope()
    env.store = LocalObjectStore(tmp_path)
    env.root = tmp_path
    docs = InMemoryDocumentRepository((env.scope, env.other_project, env.other_tenant))
    views = InMemoryExtractionRepository(docs)
    env.uow = InMemoryUnitOfWorkFactory(documents=docs, extractions=views)
    intake = IntakeService(env.store, env.uow, max_bytes=1_000_000)
    if media == "application/pdf":
        data, name = build_positioned_pdf(PAGES), "a.pdf"
    else:
        data, name = b"hello text\n", "a.txt"
    out = await intake.ingest(env.scope, Stream(data), media_type=media, filename=name)
    ext = ExtractionService(env.store, env.uow, extractors=EXTRACTORS, limits=ExtractionLimits())
    env.view = (await ext.extract(env.scope, out.document.id, out.version.id)).view
    env.svc = PageSetService(env.store, env.uow, limits)
    return env


def _tamper(root, key):
    path = os.path.join(root, *key.split("/"))
    os.chmod(path, 0o600)
    with open(path, "ab") as f:
        f.write(b" ")


@sync
async def test_build_is_idempotent_and_scoped(tmp_path):
    env = await _setup(tmp_path)
    svc, scope, view = env.svc, env.scope, env.view
    first = await svc.build(scope, view.id)
    second = await svc.build(scope, view.id)
    assert first == second
    assert first.page_count == 3
    assert first.pdfium_version == str(pdfium_version.PDFIUM_INFO)
    prefix = f"t/{scope.tenant_id}/p/{scope.project_id}/sha256/"
    assert first.manifest_key.startswith(prefix)
    assert first.manifest_key == env.store.key_for(scope, first.manifest_sha256)
    manifest = await svc.load_manifest(scope, view.id)
    assert [p["has_geometry"] for p in manifest["pages"]] == [True, False, True]
    for p in manifest["pages"]:
        assert p["png"]["key"] == env.store.key_for(scope, p["png"]["sha256"])
        assert p["png"]["key"].startswith(prefix)
        assert p["width_px"] > 0 and p["height_px"] > 0
    assert (await svc.load_png(scope, view.id, 1)).startswith(b"\x89PNG")
    geom = await svc.load_geometry(scope, view.id, 0)
    assert isinstance(geom, PageGeometry) and geom.page_index == 0
    with pytest.raises(NotFoundError):
        await svc.load_geometry(scope, view.id, 1)  # page without text
    with pytest.raises(NotFoundError):
        await svc.load_png(scope, view.id, 9)
    for other in (env.other_project, env.other_tenant):
        with pytest.raises(NotFoundError):
            await svc.build(other, view.id)
        with pytest.raises(NotFoundError):
            await svc.load_manifest(other, view.id)
        with pytest.raises(NotFoundError):
            await svc.load_png(other, view.id, 0)


@sync
async def test_tampered_png_and_geometry_are_rejected(tmp_path):
    env = await _setup(tmp_path)
    await env.svc.build(env.scope, env.view.id)
    manifest = await env.svc.load_manifest(env.scope, env.view.id)
    _tamper(env.root, manifest["pages"][0]["png"]["key"])
    with pytest.raises(ExtractionError) as exc:
        await env.svc.load_png(env.scope, env.view.id, 0)
    assert exc.value.code == "integrity_mismatch"
    _tamper(env.root, manifest["pages"][0]["geometry"]["key"])
    with pytest.raises(ExtractionError) as exc:
        await env.svc.load_geometry(env.scope, env.view.id, 0)
    assert exc.value.code == "integrity_mismatch"


@sync
async def test_tampered_manifest_is_rejected(tmp_path):
    env = await _setup(tmp_path)
    row = await env.svc.build(env.scope, env.view.id)
    _tamper(env.root, row.manifest_key)
    with pytest.raises(ExtractionError) as exc:
        await env.svc.load_manifest(env.scope, env.view.id)
    assert exc.value.code == "integrity_mismatch"


@sync
async def test_non_pdf_view_is_rejected(tmp_path):
    env = await _setup(tmp_path, media="text/plain")
    with pytest.raises(ExtractionError) as exc:
        await env.svc.build(env.scope, env.view.id)
    assert exc.value.code == "unsupported_media"


@sync
async def test_page_limit_is_enforced(tmp_path):
    env = await _setup(tmp_path, limits=PageSetLimits(max_pages=2))
    with pytest.raises(ExtractionError) as exc:
        await env.svc.build(env.scope, env.view.id)
    assert exc.value.code == "page_render_limit"
    assert await env.svc.find(env.scope, env.view.id) is None


@sync
async def test_pixel_limit_is_enforced(tmp_path):
    env = await _setup(tmp_path, limits=PageSetLimits(max_pixels=1000))
    with pytest.raises(ExtractionError) as exc:
        await env.svc.build(env.scope, env.view.id)
    assert exc.value.code == "page_render_limit"


@sync
async def test_missing_pdf_extra_fails_with_unsupported_extractor(tmp_path, monkeypatch):
    import sys

    env = await _setup(tmp_path)
    monkeypatch.setitem(sys.modules, "pypdfium2.version", None)  # makes the import raise ImportError
    with pytest.raises(ExtractionError) as exc:
        await env.svc.build(env.scope, env.view.id)
    assert exc.value.code == "unsupported_extractor"


def test_geometry_scheme_constants_are_equal():
    from rag_foundry_ingestion.page_regions import GEOMETRY_SCHEME
    from rag_foundry_jobs.page_sets import PAGE_SET_GEOMETRY_SCHEME

    assert PAGE_SET_GEOMETRY_SCHEME == GEOMETRY_SCHEME


@sync
async def test_geometry_uses_payload_derived_char_limit(tmp_path, monkeypatch):
    """A view with more characters than the default `max_chars` still builds (the limit comes from the payload)."""
    from dataclasses import dataclass

    from rag_foundry_ingestion import pdf_geometry
    from rag_foundry_ingestion.extract import base

    @dataclass(frozen=True)
    class TinyDefault(base.ExtractionLimits):
        max_chars: int = 5  # far below the view's text length

    env = await _setup(tmp_path)
    monkeypatch.setattr(pdf_geometry, "ExtractionLimits", TinyDefault)
    row = await env.svc.build(env.scope, env.view.id)
    assert row.page_count == 3
