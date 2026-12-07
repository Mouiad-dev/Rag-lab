"""PageSetService: PDF extraction view -> page PNGs, geometry JSON and one manifest (ADR-0031). Worker side only.

PDFium is imported lazily inside `build` (the API may import this module for the read methods). Every object key comes
from `store.key_for(scope, sha)`, so nothing is shared across tenants or projects. Errors carry codes only.
"""

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from rag_foundry_domain import MediaType, NotFoundError, ObjectStore, Scope, StagedObject
from rag_foundry_domain.errors import ExtractionError
from rag_foundry_domain.extraction import ExtractionView
from rag_foundry_domain.page_sets import NewPageSet, PageSet
from rag_foundry_domain.uow import UnitOfWorkFactory

from rag_foundry_ingestion.extraction import read_payload
from rag_foundry_ingestion.page_regions import GEOMETRY_SCHEME, PageGeometry

MANIFEST_SCHEMA = 1


@dataclass(frozen=True)
class PageSetLimits:
    max_pages: int = 300
    scale: float = 1.5
    max_pixels: int = 4_000_000


def _mismatch(message: str = "page set object does not match its recorded hash") -> ExtractionError:
    return ExtractionError("integrity_mismatch", message)


def _dumps(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


async def _aclose(stream: AsyncIterator[bytes]) -> None:
    close = getattr(stream, "aclose", None)
    if close is not None:
        await close()


class PageSetService:
    def __init__(self, store: ObjectStore, uow: UnitOfWorkFactory, limits: PageSetLimits | None = None) -> None:
        self._store = store
        self._uow = uow
        self._limits = limits or PageSetLimits()

    async def find(self, scope: Scope, view_id: str) -> PageSet | None:
        async with self._uow(read_only=True) as uow:
            view = await uow.extractions.get_view(scope, view_id)  # NotFoundError out of scope
            return await uow.page_sets.find(scope, view.id, GEOMETRY_SCHEME)

    async def ensure_pdf(self, scope: Scope, view_id: str) -> None:
        """Read-only check that the view belongs to a PDF version. NotFoundError out of scope; no PDFium."""
        async with self._uow(read_only=True) as uow:
            view = await uow.extractions.get_view(scope, view_id)
            version = await uow.documents.get_version(scope, view.document_id, view.document_version_id)
        if version.media_type != MediaType.APPLICATION_PDF.value:
            raise ExtractionError("unsupported_media", "page sets exist only for PDF views")

    async def build(self, scope: Scope, view_id: str) -> PageSet:
        async with self._uow(read_only=True) as uow:
            view = await uow.extractions.get_view(scope, view_id)
            existing = await uow.page_sets.find(scope, view.id, GEOMETRY_SCHEME)
            if existing is not None:
                return existing
            version = await uow.documents.get_version(scope, view.document_id, view.document_version_id)
        if version.media_type != MediaType.APPLICATION_PDF.value:
            raise ExtractionError("unsupported_media", "page sets exist only for PDF views")

        # PDFium-bound modules are imported here only (ADR-0010 D4: PDF parsing in the worker).
        try:
            import pypdfium2.version as pdfium_version
        except ImportError:
            raise ExtractionError("unsupported_extractor", "page sets need the 'pdf' extra (pypdfium2)") from None

        from rag_foundry_ingestion.extract import pdf as pdf_mod
        from rag_foundry_ingestion.page_images import render_pdf_page
        from rag_foundry_ingestion.pdf_geometry import build_page_geometry

        data = await self._read_verified(version.object_key, version.sha256, version.size_bytes)
        payload = await read_payload(self._store, scope, view)
        if payload.source_space != "pdf_page_text":
            raise ExtractionError("geometry_view_mismatch", "the view is not a PDF text view")

        def page_count() -> int:
            if pdf_mod.pdfium is None:
                raise ExtractionError("unsupported_extractor", "page rendering needs the 'pdf' extra (pypdfium2)")
            with pdf_mod._PDFIUM_LOCK:
                try:
                    doc = pdf_mod.pdfium.PdfDocument(bytes(data))
                except Exception:
                    raise ExtractionError("pdf_malformed", "the PDF cannot be opened") from None
                try:
                    return len(doc)
                finally:
                    doc.close()

        n_pages = await asyncio.to_thread(page_count)
        if n_pages < 1:
            raise ExtractionError("pdf_malformed", "the PDF has no pages")
        if n_pages > self._limits.max_pages:
            raise ExtractionError("page_render_limit", "the PDF exceeds the page render limit")

        geometries = await asyncio.to_thread(build_page_geometry, data, payload, max_pages=n_pages)
        by_page = {g.page_index: g for g in geometries}

        pages: list[dict[str, Any]] = []
        for index in range(n_pages):
            image = await asyncio.to_thread(
                render_pdf_page, data, index, scale=self._limits.scale, max_pixels=self._limits.max_pixels
            )
            png_key, png_sha = await self._put(scope, image.png)
            entry: dict[str, Any] = {
                "page_index": index,
                "png": {"key": png_key, "sha256": png_sha, "size_bytes": len(image.png)},
                "width_px": image.width,
                "height_px": image.height,
                "has_geometry": index in by_page,
            }
            geom = by_page.get(index)
            if geom is not None:
                body = _dumps(geom.to_json())
                g_key, g_sha = await self._put(scope, body)
                entry["geometry"] = {"key": g_key, "sha256": g_sha, "size_bytes": len(body)}
            pages.append(entry)

        manifest = _dumps(
            {
                "schema": MANIFEST_SCHEMA,
                "geometry_scheme": GEOMETRY_SCHEME,
                "extraction_view_id": view.id,
                "page_count": n_pages,
                "pages": pages,
            }
        )
        m_key, m_sha = await self._put(scope, manifest)
        new = NewPageSet(
            extraction_view_id=view.id,
            geometry_scheme=GEOMETRY_SCHEME,
            pdfium_version=str(pdfium_version.PDFIUM_INFO),
            page_count=n_pages,
            manifest_key=m_key,
            manifest_sha256=m_sha,
        )
        async with self._uow() as uow:
            row = await uow.page_sets.create_or_get(scope, new)
            await uow.commit()
        # create_or_get returns an existing row as is; never assume our own manifest was the one saved
        if (row.extraction_view_id, row.geometry_scheme, row.page_count) != (
            new.extraction_view_id,
            new.geometry_scheme,
            new.page_count,
        ):
            raise _mismatch("recorded page set does not match the build")
        if (row.manifest_key, row.manifest_sha256) != (new.manifest_key, new.manifest_sha256):
            # another builder won with a different manifest: it is the recorded truth, so it must verify
            await self._load_manifest_of(scope, row)
        return row

    async def load_manifest(self, scope: Scope, view_id: str) -> dict[str, Any]:
        row = await self.find(scope, view_id)
        if row is None:
            raise NotFoundError()
        return await self._load_manifest_of(scope, row)

    async def load_png(self, scope: Scope, view_id: str, page_index: int) -> bytes:
        manifest = await self.load_manifest(scope, view_id)
        entry = self._entry(manifest, page_index)
        return await self._read_object(scope, entry["png"])

    async def load_geometry(self, scope: Scope, view_id: str, page_index: int) -> PageGeometry:
        return (await self.load_geometry_and_text(scope, view_id, page_index))[0]

    async def load_geometry_and_text(self, scope: Scope, view_id: str, page_index: int) -> tuple[PageGeometry, str]:
        """The page geometry and the canonical text of the block it belongs to (needed by `regions_for`)."""
        manifest = await self.load_manifest(scope, view_id)
        entry = self._entry(manifest, page_index)
        if not entry.get("has_geometry") or "geometry" not in entry:
            raise NotFoundError()
        view = await self._view(scope, view_id)
        payload = await read_payload(self._store, scope, view)
        block = next((b for b in payload.blocks if b.page_index == page_index), None)
        if block is None:
            raise _mismatch("geometry has no matching block")
        body = await self._read_object(scope, entry["geometry"])
        try:
            raw = json.loads(body)
        except ValueError:
            raise _mismatch("page geometry is invalid") from None
        geom = PageGeometry.from_json(raw, block_length=block.end - block.start)
        if geom.page_index != page_index or geom.block_id != block.block_id:
            raise _mismatch("page geometry is invalid")
        return geom, payload.canonical_text[block.start : block.end]

    async def _view(self, scope: Scope, view_id: str) -> ExtractionView:
        async with self._uow(read_only=True) as uow:
            return await uow.extractions.get_view(scope, view_id)

    @staticmethod
    def _entry(manifest: dict[str, Any], page_index: int) -> dict[str, Any]:
        for entry in manifest["pages"]:
            if entry["page_index"] == page_index:
                return entry
        raise NotFoundError()

    async def _load_manifest_of(self, scope: Scope, row: PageSet) -> dict[str, Any]:
        if row.manifest_key != self._store.key_for(scope, row.manifest_sha256):
            raise _mismatch("manifest key does not match its hash")
        body = await self._read_all(row.manifest_key, row.manifest_sha256)
        try:
            manifest = json.loads(body)
            ok = (
                manifest["schema"] == MANIFEST_SCHEMA
                and manifest["geometry_scheme"] == row.geometry_scheme
                and manifest["page_count"] == row.page_count
                and isinstance(manifest["pages"], list)
                and len(manifest["pages"]) == row.page_count
            )
        except (ValueError, KeyError, TypeError):
            ok = False
        if not ok:
            raise _mismatch("manifest is invalid")
        return manifest

    async def _read_object(self, scope: Scope, ref: dict[str, Any]) -> bytes:
        sha = ref["sha256"]
        if ref["key"] != self._store.key_for(scope, sha):
            raise _mismatch("object key does not match its hash")
        data = await self._read_all(ref["key"], sha)
        if len(data) != ref["size_bytes"]:
            raise _mismatch("object size does not match")
        return data

    async def _read_verified(self, object_key: str, sha256: str, size_bytes: int) -> bytes:
        digest = hashlib.sha256()
        parts: list[bytes] = []
        total = 0
        stream = self._store.open_read(object_key)
        try:
            async for chunk in stream:
                total += len(chunk)
                if total > size_bytes:
                    raise _mismatch("stored object size does not match")
                digest.update(chunk)
                parts.append(chunk)
        finally:
            await _aclose(stream)
        if total != size_bytes or digest.hexdigest() != sha256:
            raise _mismatch("stored object does not match its recorded hash")
        return b"".join(parts)

    async def _read_all(self, key: str, sha256: str) -> bytes:
        digest = hashlib.sha256()
        parts: list[bytes] = []
        stream = self._store.open_read(key)
        try:
            async for chunk in stream:
                digest.update(chunk)
                parts.append(chunk)
        finally:
            await _aclose(stream)
        if digest.hexdigest() != sha256:
            raise _mismatch()
        return b"".join(parts)

    async def _put(self, scope: Scope, body: bytes) -> tuple[str, str]:
        sha = hashlib.sha256(body).hexdigest()
        key = self._store.key_for(scope, sha)

        async def one() -> AsyncIterator[bytes]:
            yield body

        staged = await self._store.stage(one(), max_bytes=len(body))
        committed = False
        try:
            await self._store.commit(staged, key)
            committed = True
        except BaseException:
            if not committed:
                await self._discard_quietly(staged)
            raise
        return key, sha

    async def _discard_quietly(self, staged: StagedObject) -> None:
        try:
            await asyncio.shield(self._store.discard(staged))
        except Exception:
            pass


__all__ = ["PageSetLimits", "PageSetService"]
