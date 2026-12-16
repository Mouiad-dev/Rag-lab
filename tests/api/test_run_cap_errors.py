import asyncio
import json

import pytest
from rag_foundry_api.errors import _run_error
from rag_foundry_domain.errors import RunError


@pytest.mark.parametrize("code", ["monthly_cap_reached", "cost_unbounded"])
def test_cap_errors_map_to_409(code):
    response = asyncio.run(_run_error(None, RunError(code)))
    body = json.loads(response.body)
    assert response.status_code == 409 and body["error"]["code"] == code
    assert "paid steps are stopped" in body["error"]["message"]
