import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_security = str(ROOT / "tests" / "security")
if _security not in sys.path:
    sys.path.insert(0, _security)

from inventory import is_security  # noqa: E402


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    for item in items:
        try:
            relpath = Path(str(item.path)).resolve().relative_to(ROOT).as_posix()
        except ValueError:
            continue
        if is_security(relpath, item.originalname or item.name):
            item.add_marker(pytest.mark.security)
