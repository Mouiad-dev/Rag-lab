"""Saved retrieval pipelines: tenant/project scoped records with immutable revisions (ADR-0028).

The spec is opaque canonical JSON; the domain does not depend on the contracts package.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from rag_foundry_domain.documents import Scope

NAME_MAX = 100
DESCRIPTION_MAX = 500
SPEC_MAX_BYTES = 16_384
LIST_LIMIT_MAX = 100


def spec_sha256_of(spec_json: str) -> str:
    return hashlib.sha256(spec_json.encode("utf-8")).hexdigest()


def normalize_name(name: str) -> str:
    return unicodedata.normalize("NFC", name)


NL_TAB = chr(10) + chr(9)
NUL = chr(0)


def _has_control(text: str, allowed: str = "") -> bool:
    return any(ord(ch) < 0x20 and ch not in allowed for ch in text)


def validate_page(offset: int, limit: int) -> None:
    if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= LIST_LIMIT_MAX:
        raise ValueError("invalid page")


@dataclass(frozen=True)
class NewSavedPipeline:
    name: str
    description: str
    spec_json: str
    spec_schema_version: int
    spec_sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not isinstance(self.description, str):
            raise ValueError("invalid pipeline")
        name = normalize_name(self.name)
        if not 1 <= len(name) <= NAME_MAX or not name.strip() or _has_control(name):
            raise ValueError("invalid pipeline name")
        object.__setattr__(self, "name", name)
        if len(self.description) > DESCRIPTION_MAX or _has_control(self.description, NL_TAB):
            raise ValueError("invalid pipeline description")
        if not isinstance(self.spec_json, str):
            raise ValueError("invalid pipeline spec")
        try:
            encoded = self.spec_json.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("invalid pipeline spec") from None
        if not encoded or len(encoded) > SPEC_MAX_BYTES or NUL in self.spec_json:
            raise ValueError("invalid pipeline spec")
        if type(self.spec_schema_version) is not int or self.spec_schema_version < 1:
            raise ValueError("invalid pipeline spec version")
        if self.spec_sha256 != hashlib.sha256(encoded).hexdigest():
            raise ValueError("pipeline spec hash mismatch")


@dataclass(frozen=True)
class SavedPipeline:
    id: str
    tenant_id: str
    project_id: str
    revision: int
    name: str
    description: str
    spec_json: str
    spec_schema_version: int
    spec_sha256: str
    created_by: str
    updated_by: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class PipelineSummary:
    id: str
    tenant_id: str
    project_id: str
    revision: int
    name: str
    description: str
    spec_schema_version: int
    spec_sha256: str
    created_by: str
    updated_by: str
    created_at: datetime
    updated_at: datetime


@runtime_checkable
class PipelineRepository(Protocol):
    async def create(self, scope: Scope, new: NewSavedPipeline, *, actor: str) -> SavedPipeline: ...

    async def list(self, scope: Scope, *, offset: int = 0, limit: int = 50) -> list[PipelineSummary]: ...

    async def get(self, scope: Scope, pipeline_id: str) -> SavedPipeline: ...

    async def get_revision(self, scope: Scope, pipeline_id: str, revision: int) -> SavedPipeline: ...

    async def add_revision(
        self, scope: Scope, pipeline_id: str, new: NewSavedPipeline, *, expected_revision: int, actor: str
    ) -> SavedPipeline: ...

    async def delete(self, scope: Scope, pipeline_id: str) -> None: ...
