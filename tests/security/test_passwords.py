from __future__ import annotations

import pytest
from argon2 import PasswordHasher
from rag_foundry_api.passwords import PasswordPolicyError, PasswordService


@pytest.fixture
def service() -> PasswordService:
    return PasswordService(PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))


def test_hash_verify_and_invalid_hash(service: PasswordService) -> None:
    stored_hash = service.hash("Better phrase! 7482")

    assert stored_hash.startswith("$argon2id$")
    assert service.verify(stored_hash, "Better phrase! 7482")
    assert not service.verify(stored_hash, "Different phrase! 7482")
    assert not service.verify("not a hash", "Better phrase! 7482")


def test_needs_rehash_tracks_hasher_parameters(service: PasswordService) -> None:
    weaker_hash = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, hash_len=16, salt_len=8).hash(
        "Better phrase! 7482"
    )

    assert service.needs_rehash(weaker_hash)
    assert not service.needs_rehash(service.hash("Better phrase! 7482"))


@pytest.mark.parametrize(
    ("password", "username", "code"),
    [
        ("short", "guest", "too_short"),
        ("a" * 129, "guest", "too_long"),
        ("MyAccount! 123", "account", "contains_username"),
        ("password123456", "guest", "too_common"),
        ("aaaaaaaaaaaa", "guest", "one_char"),
    ],
)
def test_password_policy_errors(service: PasswordService, password: str, username: str, code: str) -> None:
    with pytest.raises(PasswordPolicyError) as error:
        service.check_policy(password, username)

    assert error.value.code == code


def test_password_policy_allows_strong_english_and_arabic(
    service: PasswordService,
) -> None:
    service.check_policy("CalmRiver! 748", "guest")
    service.check_policy(
        "\u0627\u0628\u062a\u062b\u062c\u062d\u062e\u062f\u0630\u0631\u0632\u0633\u0634\u0635",
        "guest",
    )


def test_temporary_passwords_are_unique_and_valid(service: PasswordService) -> None:
    first = service.generate_temporary_password()
    second = service.generate_temporary_password()

    assert len(first) == 20
    assert first != second
    service.check_policy(first, "guest")
    service.check_policy(second, "guest")


def test_dummy_verify_does_not_raise(service: PasswordService) -> None:
    service.dummy_verify("Unknown account password")
