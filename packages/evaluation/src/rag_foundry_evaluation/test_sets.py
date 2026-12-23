"""Read-only, project-scoped discovery of operator supplied evaluation datasets."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from .dataset import EvalDataset, load_dataset
from .errors import EvaluationError

_LOG = logging.getLogger(__name__)
_MAX_FILE_BYTES = 4 * 1024 * 1024
_MAX_FILES = 50


class _Scope(Protocol):
    tenant_id: str
    project_id: str


class TestSetInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset_id: str
    dataset_version: str
    description: str
    n_questions: int
    languages: tuple[str, ...]


class TestSetStore:
    __test__ = False

    def __init__(self, root: Path | None) -> None:
        self.root = root

    @staticmethod
    def _info(dataset: EvalDataset) -> TestSetInfo:
        cases = tuple(case for case in dataset.cases if case.split in ("dev", "validation"))
        return TestSetInfo(
            dataset_id=dataset.dataset_id,
            dataset_version=dataset.dataset_version,
            description=dataset.description,
            n_questions=len(cases),
            languages=tuple(sorted({case.language for case in cases})),
        )

    def _paths(self, scope: _Scope) -> tuple[Path, Path] | None:
        if self.root is None:
            return None
        root = self.root
        identifiers = (scope.tenant_id, scope.project_id)
        if any(item in (".", "..") or "/" in item or "\\" in item or Path(item).is_absolute() for item in identifiers):
            return None
        tenant_folder = root / scope.tenant_id
        folder = tenant_folder / scope.project_id
        # Check the lexical path before resolving so a symlinked project folder is rejected.
        if tenant_folder.is_symlink() or folder.is_symlink():
            return None
        try:
            root_resolved = root.resolve()
            folder_resolved = folder.resolve()
            folder_resolved.relative_to(root_resolved)
        except (OSError, ValueError):
            return None
        return folder, folder_resolved

    def _load(self, folder_resolved: Path, path: Path) -> EvalDataset | None:
        if path.is_symlink():
            return None
        try:
            path.resolve().relative_to(folder_resolved)
            path.resolve().relative_to((self.root).resolve())
            if path.stat().st_size > _MAX_FILE_BYTES:
                return None
            return load_dataset(path)
        except EvaluationError as exc:
            _LOG.warning("invalid evaluation test set: %s", exc.code)
            return None
        except (OSError, ValueError):
            return None

    def _datasets(self, scope: _Scope) -> tuple[EvalDataset, ...]:
        paths = self._paths(scope)
        if paths is None:
            return ()
        folder, folder_resolved = paths
        try:
            candidates = sorted(folder.glob("*.json"))[:_MAX_FILES]
        except OSError:
            return ()
        found: dict[str, EvalDataset] = {}
        duplicates: set[str] = set()
        for path in candidates:
            dataset = self._load(folder_resolved, path)
            if dataset is None:
                continue
            if dataset.dataset_id in found:
                duplicates.add(dataset.dataset_id)
            else:
                found[dataset.dataset_id] = dataset
        return tuple(found[key] for key in sorted(found) if key not in duplicates)

    def list(self, scope: _Scope) -> tuple[TestSetInfo, ...]:
        return tuple(self._info(dataset) for dataset in self._datasets(scope))

    def get(self, scope: _Scope, dataset_id: str) -> EvalDataset:
        for dataset in self._datasets(scope):
            if dataset.dataset_id == dataset_id:
                return dataset
        raise KeyError(dataset_id)
