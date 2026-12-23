"""Password hashing and policy helpers for the API."""

from __future__ import annotations

import importlib.resources
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError


class PasswordPolicyError(ValueError):
    """A password failed a named policy rule."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _load_common_passwords() -> frozenset[str]:
    resource = importlib.resources.files("rag_foundry_api").joinpath("data", "common_passwords.txt")
    with resource.open("r", encoding="utf-8") as common_file:
        return frozenset(line.strip().casefold() for line in common_file if line.strip() and not line.startswith("#"))


_COMMON_PASSWORDS = _load_common_passwords()


class PasswordService:
    """Hash, verify, and apply basic policy to user passwords."""

    def __init__(self, hasher: PasswordHasher | None = None) -> None:
        self._hasher = hasher if hasher is not None else PasswordHasher()
        self._dummy_hash = self._hasher.hash(secrets.token_urlsafe(32))

    def hash(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify(self, stored_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(stored_hash, password)
        except (VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, stored_hash: str) -> bool:
        try:
            return self._hasher.check_needs_rehash(stored_hash)
        except (VerificationError, InvalidHashError):
            return True

    def dummy_verify(self, password: str) -> None:
        self.verify(self._dummy_hash, password)

    def check_policy(self, password: str, username: str) -> None:
        if len(password) < 12:
            raise PasswordPolicyError("too_short")
        if len(password) > 128:
            raise PasswordPolicyError("too_long")

        folded = password.casefold()
        folded_username = username.casefold()
        if folded_username and folded_username in folded:
            raise PasswordPolicyError("contains_username")
        if folded in _COMMON_PASSWORDS:
            raise PasswordPolicyError("too_common")
        if len(set(password)) == 1:
            raise PasswordPolicyError("one_char")

    @staticmethod
    def generate_temporary_password() -> str:
        return secrets.token_urlsafe(15)
