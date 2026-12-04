import sys
from pathlib import Path

import pytest
from rag_foundry_tools.sql import SqliteReadonlySource

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from sql_support import CATALOG, _build  # noqa: E402


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "demo.db"
    _build(path)
    return path


@pytest.fixture
def source(db_path):
    return SqliteReadonlySource(db_path, CATALOG, timeout_s=2, row_cap=200)
