import asyncio
import dataclasses
from datetime import datetime

import pytest
from rag_foundry_domain.approval_testing import (
    APPROVAL_REPOSITORY_CHECKS,
    NOW,
    InMemoryApprovalRequestRepository,
    make_request,
)
from rag_foundry_domain.approvals import ApprovalRequestRepository
from rag_foundry_domain.errors import ApprovalError
from rag_foundry_domain.testing import make_scope


async def _factory():
    return InMemoryApprovalRequestRepository()


@pytest.mark.parametrize("check", APPROVAL_REPOSITORY_CHECKS, ids=lambda check: check.__name__)
def test_in_memory_approval_repository_checks(check):
    asyncio.run(check(_factory))


def test_implements_port():
    assert isinstance(InMemoryApprovalRequestRepository(), ApprovalRequestRepository)


def test_error_codes():
    assert ApprovalError("approval_expired").code == "approval_expired"
    with pytest.raises(ValueError):
        ApprovalError("other")


def test_request_validation():
    base = make_request(make_scope())
    with pytest.raises(ValueError):
        dataclasses.replace(base, status="expired")
    with pytest.raises(ValueError):
        dataclasses.replace(base, args_json="x" * (16 * 1024 + 1))
    assert dataclasses.replace(base, args_json="x" * (16 * 1024))
    with pytest.raises(ValueError):
        dataclasses.replace(base, args_sha256="nothex")
    with pytest.raises(ValueError):
        dataclasses.replace(base, requested_at=datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        dataclasses.replace(base, expires_at=datetime(2026, 1, 1))
    with pytest.raises(ValueError):
        base.effective_status(datetime(2026, 1, 1))


def test_effective_status_boundary():
    request = make_request(make_scope())
    assert request.effective_status(NOW) == "pending"
    assert request.effective_status(request.expires_at) == "expired"


def test_create_rejects_decided_request():
    repo = InMemoryApprovalRequestRepository()
    decided = dataclasses.replace(make_request(make_scope()), status="approved")
    with pytest.raises(ValueError):
        asyncio.run(repo.create(decided))
