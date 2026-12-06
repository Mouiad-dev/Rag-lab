import json
from pathlib import Path

import pytest
from inventory import is_security

ROOT = Path(__file__).resolve().parents[2]
MAP = json.loads(Path(__file__).with_name("sandbox_isolation_map.json").read_text(encoding="utf-8"))
CATEGORIES = ("host", "cross_run", "secrets", "persistence")


def _nodeids():
    for category, lists in MAP.items():
        for kind, ids in lists.items():
            for nodeid in ids:
                yield category, kind, nodeid


def test_map_has_exactly_the_four_categories():
    assert set(MAP) == set(CATEGORIES)


@pytest.mark.parametrize("category", CATEGORIES)
def test_category_has_an_offline_nodeid(category):
    assert MAP[category]["offline"]


def test_every_nodeid_names_a_real_function():
    for _category, _kind, nodeid in _nodeids():
        file, name = nodeid.split("::")
        assert f"def {name}(" in (ROOT / file).read_text(encoding="utf-8"), nodeid


def test_every_nodeid_is_in_the_security_inventory():
    for _category, _kind, nodeid in _nodeids():
        file, name = nodeid.split("::")
        assert is_security(file, name), nodeid
