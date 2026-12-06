"""In-memory auth repositories: shared contract checks, model validation and no raw token storage."""

import asyncio
import dataclasses

import pytest
from rag_foundry_domain.auth import (
    ApiToken,
    ApiTokenRepository,
    AuthAuditRepository,
    ProjectAuthPolicyRepository,
)
from rag_foundry_domain.auth_testing import (
    AUTH_REPOSITORY_CHECKS,
    NOW,
    in_memory_auth_repos,
    make_token,
)
from rag_foundry_domain.documents import new_id
from rag_foundry_domain.uow import WRITE_METHODS
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory


async def _factory():
    return in_memory_auth_repos()


@pytest.mark.parametrize("check", AUTH_REPOSITORY_CHECKS, ids=lambda check: check.__name__)
def test_in_memory_auth_repository_checks(check):
    asyncio.run(check(_factory))


def test_implements_ports():
    repos = in_memory_auth_repos()
    assert isinstance(repos.tokens, ApiTokenRepository)
    assert isinstance(repos.audit, AuthAuditRepository)
    assert isinstance(repos.policies, ProjectAuthPolicyRepository)


def test_token_validation():
    base = make_token()
    bad_values = [
        {"public_id": "ABCDEFGH"},
        {"public_id": "abcdefg1"},
        {"public_id": "abcdefg"},
        {"sha256": "A" * 64},
        {"sha256": "a" * 63},
        {"sha256": "ragf_" + "a" * 8 + "_" + "b" * 43},  # a raw token is not a digest
        {"project_ids": ()},
        {"project_ids": (base.project_ids[0], base.project_ids[0])},
        {"project_ids": ["not-a-uuid"]},
        {"project_ids": ("not-a-uuid",)},
        {"tenant_id": "not-a-uuid"},
        {"actor_id": "local-dev"},
        {"actor_id": "Alice"},
        {"actor_id": "-alice"},
        {"actor_id": "a" * 129},
        {"role": "owner"},
        {"created_by": ""},
        {"expires_at": base.created_at},
        {"revoked_at": NOW},
        {"revoked_by": "admin"},
    ]
    for change in bad_values:
        with pytest.raises(ValueError):
            dataclasses.replace(base, **change)
    assert dataclasses.replace(base, actor_id="a" * 128, role="admin", revoked_at=NOW, revoked_by="local-dev")
    assert dataclasses.replace(base, project_ids=(new_id(), new_id()))


def test_token_repr_hides_digest():
    token = make_token()
    assert token.sha256 not in repr(token)


def test_uow_exposes_auth_families():
    assert WRITE_METHODS["tokens"] == frozenset({"create", "revoke"})
    assert WRITE_METHODS["auth_audit"] == frozenset({"append"})
    assert WRITE_METHODS["auth_policies"] == frozenset({"set"})

    async def run():
        factory = InMemoryUnitOfWorkFactory()
        token = make_token()
        async with factory() as uow:
            await uow.tokens.create(token)
            await uow.commit()
        async with factory(read_only=True) as uow:
            assert await uow.tokens.find_by_digest(token.sha256) == token
            with pytest.raises(RuntimeError, match="read-only unit of work"):
                await uow.tokens.revoke(token.tenant_id, token.id, "admin", NOW)
        async with factory() as uow:  # no commit: rolled back
            await uow.tokens.revoke(token.tenant_id, token.id, "admin", NOW)
        async with factory(read_only=True) as uow:
            assert (await uow.tokens.get(token.tenant_id, token.id)).revoked_at is None

    asyncio.run(run())


def test_api_token_type_is_frozen():
    token = make_token()
    assert isinstance(token, ApiToken)
    with pytest.raises(dataclasses.FrozenInstanceError):
        token.role = "admin"  # type: ignore[misc]
