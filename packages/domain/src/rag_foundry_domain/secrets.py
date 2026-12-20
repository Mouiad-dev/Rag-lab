"""Secret encryption port and value types."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pydantic import SecretStr


@dataclass(frozen=True)
class SealedSecret:
    key_id: str
    nonce: bytes
    ciphertext: bytes


class SecretCipher(Protocol):
    @property
    def current_key_id(self) -> str: ...

    def seal(self, plaintext: SecretStr, aad: bytes) -> SealedSecret: ...

    def open(self, sealed: SealedSecret, aad: bytes) -> SecretStr: ...


class SecretCipherError(Exception):
    def __init__(self, code: str) -> None:
        if code not in {"key_unknown", "decrypt_failed"}:
            raise ValueError("invalid secret cipher error code")
        self.code = code
        super().__init__(code)


def credential_aad(tenant_id: str, credential_id: str, endpoint_id: str, key_id: str) -> bytes:
    for field in (tenant_id, credential_id, endpoint_id, key_id):
        if not field or "|" in field:
            raise ValueError("invalid credential aad field")
    return f"rag-foundry/credential/v1|{tenant_id}|{credential_id}|{endpoint_id}|{key_id}".encode()
