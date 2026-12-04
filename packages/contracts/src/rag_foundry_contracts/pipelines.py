"""Retrieval pipeline spec contract, version 1.

Structural checks only. Technique, index and availability rules live in the validator.
Execution order: retriever, then selectors in list order, then the reranker.
"""

import hashlib
import json
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from rag_foundry_contracts.runs import TechniqueId
from rag_foundry_contracts.source import _Model

MAX_SELECTORS = 2
MAX_SPEC_BYTES = 16_384
# Lowercase only, so one index version always has one canonical form and one hash.
UUID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


class StageRef(_Model):
    technique_id: TechniqueId
    config: dict[str, JsonValue] = Field(default_factory=dict)


class RetrievalPipelineSpec(_Model):
    schema_version: Literal[1]
    index_version_id: str = Field(pattern=UUID_PATTERN)
    retriever: StageRef
    selectors: tuple[StageRef, ...] = Field(default=(), max_length=MAX_SELECTORS)
    reranker: StageRef | None = None

    @model_validator(mode="after")
    def _check_size(self) -> Self:
        if len(canonical_json(self).encode("utf-8")) > MAX_SPEC_BYTES:
            raise ValueError("pipeline_too_large")
        return self


def canonical_json(spec: RetrievalPipelineSpec) -> str:
    return json.dumps(
        spec.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def spec_sha256(spec: RetrievalPipelineSpec) -> str:
    return hashlib.sha256(canonical_json(spec).encode("utf-8")).hexdigest()
