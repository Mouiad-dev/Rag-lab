import base64
import os

import pytest
from pydantic import SecretStr
from rag_foundry_core.settings import Settings
from rag_foundry_domain.secrets import SealedSecret, SecretCipherError, credential_aad
from rag_foundry_storage.secret_cipher import AesGcmSecretCipher


@pytest.fixture
def key():
    return os.urandom(32)


@pytest.fixture
def cipher(key):
    return AesGcmSecretCipher(("k1", key), {})


def test_round_trip_and_ciphertext_hides_plaintext(cipher):
    plaintext = "throwaway-provider-secret-7d4e"
    sealed = cipher.seal(SecretStr(plaintext), b"aad")
    assert cipher.open(sealed, b"aad").get_secret_value() == plaintext
    assert plaintext.encode() not in sealed.ciphertext
    assert len(sealed.nonce) == 12


def test_each_seal_uses_a_different_nonce(cipher):
    first = cipher.seal(SecretStr("throwaway-value"), b"aad")
    second = cipher.seal(SecretStr("throwaway-value"), b"aad")
    assert first.nonce != second.nonce


@pytest.mark.parametrize("failure", ["wrong_key", "wrong_aad", "changed_ciphertext"])
def test_authentication_failures_have_safe_error_code(cipher, key, failure):
    aad = credential_aad("tenant-a", "credential-a", "openai", "k1")
    sealed = cipher.seal(SecretStr("throwaway-provider-secret"), aad)
    if failure == "wrong_key":
        target = AesGcmSecretCipher(("k1", os.urandom(32)), {})
        target_aad = aad
    elif failure == "wrong_aad":
        target = cipher
        target_aad = credential_aad("tenant-b", "credential-a", "openai", "k1")
    else:
        target = cipher
        target_aad = aad
        damaged = bytearray(sealed.ciphertext)
        damaged[0] ^= 1
        sealed = SealedSecret(sealed.key_id, sealed.nonce, bytes(damaged))
    with pytest.raises(SecretCipherError) as exc:
        target.open(sealed, target_aad)
    assert exc.value.code == "decrypt_failed"


@pytest.mark.parametrize("position", range(4))
def test_credential_aad_rejects_separator_without_echo(position):
    fields = ["tenant", "credential", "endpoint", "k1"]
    fields[position] = "bad|canary"
    with pytest.raises(ValueError) as exc:
        credential_aad(*fields)
    assert "canary" not in str(exc.value)


@pytest.mark.parametrize("position", range(4))
def test_credential_aad_rejects_empty_field(position):
    fields = ["tenant", "credential", "endpoint", "k1"]
    fields[position] = ""
    with pytest.raises(ValueError):
        credential_aad(*fields)


def test_changed_credential_aad_fails(cipher):
    sealed = cipher.seal(
        SecretStr("throwaway-provider-secret"),
        credential_aad("tenant-a", "credential-a", "openai", "k1"),
    )
    with pytest.raises(SecretCipherError) as exc:
        cipher.open(sealed, credential_aad("tenant-a", "credential-b", "openai", "k1"))
    assert exc.value.code == "decrypt_failed"


def test_unknown_key_id():
    cipher = AesGcmSecretCipher(("k1", os.urandom(32)), {})
    with pytest.raises(SecretCipherError) as exc:
        cipher.open(SealedSecret("missing", os.urandom(12), os.urandom(32)), b"aad")
    assert exc.value.code == "key_unknown"


def test_previous_key_opens_old_sealed_secret():
    old_key = os.urandom(32)
    old_cipher = AesGcmSecretCipher(("old", old_key), {})
    aad = credential_aad("tenant", "credential", "endpoint", "old")
    sealed = old_cipher.seal(SecretStr("throwaway-rotated-secret"), aad)
    rotated = AesGcmSecretCipher(("new", os.urandom(32)), {"old": old_key})
    assert rotated.open(sealed, aad).get_secret_value() == "throwaway-rotated-secret"


def test_cipher_and_error_representations_hide_key_and_plaintext():
    key = os.urandom(32)
    cipher = AesGcmSecretCipher(("key-id-only", key), {})
    cipher.seal(SecretStr("throwaway-repr-secret"), b"aad")
    error = SecretCipherError("decrypt_failed")
    for representation in (repr(cipher), str(cipher), repr(error), str(error)):
        assert "throwaway-repr-secret" not in representation
        assert key.hex() not in representation
        assert key.decode("latin1") not in representation
    assert "key-id-only" in repr(cipher)


def test_from_settings_unset_key_disables_cipher():
    assert AesGcmSecretCipher.from_settings(Settings()) is None


def test_from_settings_builds_keyring():
    current = os.urandom(32)
    previous = os.urandom(32)

    def encode(value):
        return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")

    configured = Settings(
        secrets_key=encode(current),
        secrets_key_id="new",
        secrets_previous_keys=f"old:{encode(previous)}",
    )
    cipher = AesGcmSecretCipher.from_settings(configured)
    assert cipher is not None
    assert cipher.current_key_id == "new"
    aad = credential_aad("tenant", "credential", "endpoint", "old")
    old = AesGcmSecretCipher(("old", previous), {}).seal(SecretStr("throwaway-from-settings"), aad)
    assert cipher.open(old, aad).get_secret_value() == "throwaway-from-settings"
