"""AES-GCM implementation of the domain secret cipher port."""

from __future__ import annotations

import base64
import binascii
import os
from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr
from rag_foundry_domain.secrets import SealedSecret, SecretCipherError

if TYPE_CHECKING:
    from rag_foundry_core.settings import Settings


def _decode_key(value: str) -> bytes:
    try:
        raw = value.encode("ascii")
        key = base64.b64decode(raw + b"=" * (-len(raw) % 4), altchars=b"-_", validate=True)
    except (UnicodeEncodeError, ValueError, binascii.Error):
        raise ValueError("invalid configured secret key") from None
    if len(key) != 32:
        raise ValueError("invalid configured secret key")
    return key


class AesGcmSecretCipher:
    def __init__(self, current: tuple[str, bytes], previous: Mapping[str, bytes]) -> None:
        key_id, key = current
        keys = {key_id: bytes(key)}
        for previous_id, previous_key in previous.items():
            if previous_id == key_id or previous_id in keys:
                raise ValueError("invalid configured secret key ids")
            keys[previous_id] = bytes(previous_key)
        if any(len(item) != 32 for item in keys.values()):
            raise ValueError("invalid configured secret key")
        self._current_key_id = key_id
        self._keys = MappingProxyType(keys)

    @property
    def current_key_id(self) -> str:
        return self._current_key_id

    def seal(self, plaintext: SecretStr, aad: bytes) -> SealedSecret:
        nonce = os.urandom(12)
        ciphertext = AESGCM(self._keys[self._current_key_id]).encrypt(
            nonce, plaintext.get_secret_value().encode("utf-8"), aad
        )
        return SealedSecret(self._current_key_id, nonce, ciphertext)

    def open(self, sealed: SealedSecret, aad: bytes) -> SecretStr:
        key = self._keys.get(sealed.key_id)
        if key is None:
            raise SecretCipherError("key_unknown")
        try:
            plaintext = AESGCM(key).decrypt(sealed.nonce, sealed.ciphertext, aad)
            return SecretStr(plaintext.decode("utf-8"))
        except (InvalidTag, ValueError, UnicodeDecodeError):
            raise SecretCipherError("decrypt_failed") from None

    @classmethod
    def from_settings(cls, settings: Settings) -> AesGcmSecretCipher | None:
        if settings.secrets_key is None:
            return None
        current = (settings.secrets_key_id, _decode_key(settings.secrets_key.get_secret_value()))
        previous: dict[str, bytes] = {}
        if settings.secrets_previous_keys is not None:
            for entry in settings.secrets_previous_keys.get_secret_value().split(","):
                key_id, encoded = entry.split(":", 1)
                previous[key_id] = _decode_key(encoded)
        return cls(current, previous)

    def __repr__(self) -> str:
        return f"AesGcmSecretCipher(key_ids={tuple(self._keys)})"

    __str__ = __repr__
