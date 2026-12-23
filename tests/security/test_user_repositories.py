"""In-memory user and refresh token contract checks."""

import asyncio
import dataclasses

import pytest
from rag_foundry_domain.users import RefreshToken, RefreshTokenRepository, User, UserRepository
from rag_foundry_domain.users_testing import (
    NOW,
    USER_REPOSITORY_CHECKS,
    in_memory_user_repos,
    make_refresh,
    make_user,
)


async def _factory():
    return in_memory_user_repos()


@pytest.mark.parametrize("check", USER_REPOSITORY_CHECKS, ids=lambda check: check.__name__)
def test_in_memory_user_repository_checks(check):
    asyncio.run(check(_factory))


def test_implements_ports():
    repos = in_memory_user_repos()
    assert isinstance(repos.users, UserRepository)
    assert isinstance(repos.refresh, RefreshTokenRepository)


def test_user_validation_and_repr():
    user = make_user(display_name="\u0627\u0644\u064a\u0633")
    assert isinstance(user, User)
    assert user.password_hash not in repr(user)
    invalid = [
        {"username": "Alice"},
        {"username": "local-dev"},
        {"username": "ab"},
        {"display_name": ""},
        {"display_name": "a\nb"},
        {"password_hash": "raw-password"},
        {"role": "owner"},
        {"project_ids": ()},
        {"project_ids": (user.project_ids[0], user.project_ids[0])},
        {"disabled": 1},
        {"password_changed_at": NOW.replace(microsecond=1)},
    ]
    for change in invalid:
        with pytest.raises(ValueError):
            dataclasses.replace(user, **change)


def test_refresh_validation_and_repr():
    token = make_refresh()
    assert isinstance(token, RefreshToken)
    assert token.sha256 not in repr(token)
    for change in (
        {"sha256": "x" * 64},
        {"expires_at": token.created_at},
        {"persistent": 1},
        {"used_at": NOW.replace(tzinfo=None)},
    ):
        with pytest.raises(ValueError):
            dataclasses.replace(token, **change)


def test_username_must_be_ascii():
    from rag_foundry_domain.users import normalize_username

    with pytest.raises(ValueError):
        normalize_username("\u212aalice")
    assert normalize_username("  Alice ") == "alice"


def test_find_by_username_returns_none_for_malformed_input():
    from rag_foundry_domain.users_testing import InMemoryUserRepository

    repo = InMemoryUserRepository()
    assert asyncio.run(repo.find_by_username("\u212aalice")) is None
    assert asyncio.run(repo.find_by_username("no spaces allowed")) is None
