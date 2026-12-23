from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from rag_foundry_evaluation.dataset import EvalDataset, dump_dataset
from rag_foundry_evaluation.test_sets import TestSetStore


def _dataset(dataset_id: str = "set-a", question: str = "SECRET QUESTION") -> EvalDataset:
    return EvalDataset.model_validate(
        {
            "format": "rag-foundry.eval-dataset",
            "format_version": "1",
            "dataset_id": dataset_id,
            "dataset_version": "1",
            "description": "fixture",
            "documents": [{"doc_key": "doc-a", "text_sha256": "0" * 64, "length": 4}],
            "cases": [
                {
                    "case_id": "case-a",
                    "question": question,
                    "language": "en",
                    "split": "dev",
                    "answerable": False,
                    "relevant": [],
                },
                {
                    "case_id": "case-held",
                    "question": "held out",
                    "language": "ar",
                    "split": "held_out",
                    "answerable": False,
                    "relevant": [],
                },
            ],
        }
    )


def _scope(tenant: str = "tenant-a", project: str = "project-a"):
    return SimpleNamespace(tenant_id=tenant, project_id=project)


def _write(root: Path, dataset: EvalDataset, name: str = "set.json") -> Path:
    path = root / "tenant-a" / "project-a" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_dataset(dataset), encoding="utf-8")
    return path


def test_list_get_and_other_project_isolation(tmp_path: Path) -> None:
    store = TestSetStore(tmp_path)
    _write(tmp_path, _dataset())
    _write(tmp_path, _dataset("set-b"), name="other.json")
    other = tmp_path / "tenant-a" / "project-b" / "other.json"
    other.parent.mkdir(parents=True)
    other.write_text(dump_dataset(_dataset("project-b-set")), encoding="utf-8")

    rows = store.list(_scope())
    assert [row.dataset_id for row in rows] == ["set-a", "set-b"]
    assert rows[0].n_questions == 1
    assert rows[0].languages == ("en",)
    assert store.get(_scope(), "set-a").dataset_id == "set-a"
    assert store.list(_scope(project="project-b"))[0].dataset_id == "project-b-set"
    with pytest.raises(KeyError):
        store.get(_scope(), "project-b-set")


@pytest.mark.parametrize("tenant,project", [("tenant-a", ".."), ("..", "project-a")])
def test_dotdot_scope_cannot_read_or_list_outside_scope(tmp_path: Path, tenant: str, project: str) -> None:
    root = tmp_path / "root"
    text = dump_dataset(_dataset())
    (root / "tenant-a").mkdir(parents=True)
    (root / "tenant-a" / "set.json").write_text(text, encoding="utf-8")
    (root / "set.json").write_text(text, encoding="utf-8")
    (tmp_path / "project-a").mkdir()
    (tmp_path / "project-a" / "set.json").write_text(text, encoding="utf-8")
    store = TestSetStore(root)
    scope = _scope(tenant, project)
    assert store.list(scope) == ()
    with pytest.raises(KeyError):
        store.get(scope, "set-a")


def test_folder_symlink_is_skipped(tmp_path: Path) -> None:
    store = TestSetStore(tmp_path)
    _write(tmp_path, _dataset())
    assert [row.dataset_id for row in store.list(_scope())] == ["set-a"]
    alias = tmp_path / "tenant-a" / "project-b"
    try:
        alias.symlink_to(tmp_path / "tenant-a" / "project-a", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable")
    assert store.list(_scope(project="project-b")) == ()


def test_file_symlink_is_skipped(tmp_path: Path) -> None:
    store = TestSetStore(tmp_path)
    folder = tmp_path / "tenant-a" / "project-a"
    folder.mkdir(parents=True)
    target = folder / "target.txt"
    target.write_text(dump_dataset(_dataset()), encoding="utf-8")
    try:
        (folder / "linked.json").symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable")
    assert store.list(_scope()) == ()


def test_oversize_and_duplicate_dataset_ids_are_skipped(tmp_path: Path) -> None:
    store = TestSetStore(tmp_path)
    _write(tmp_path, _dataset("duplicate"), name="a.json")
    _write(tmp_path, _dataset("duplicate"), name="b.json")
    huge = tmp_path / "tenant-a" / "project-a" / "large.json"
    huge.write_bytes(b" " * (4 * 1024 * 1024 + 1))
    assert store.list(_scope()) == ()
    with pytest.raises(KeyError):
        store.get(_scope(), "duplicate")


def test_invalid_file_log_includes_code_only(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "tenant-a" / "project-a" / "invalid.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"question": "SECRET QUESTION", "not": "a dataset"}), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="rag_foundry_evaluation.test_sets"):
        assert TestSetStore(tmp_path).list(_scope()) == ()
    assert "invalid_dataset" in caplog.text
    assert "SECRET QUESTION" not in caplog.text
    assert "format_version" not in caplog.text
