"""Key presence status for settings views. Reports only a derived status, never a value."""

from typing import Literal

from rag_foundry_providers.adapters._keys import read_api_key
from rag_foundry_providers.errors import MissingCredentialError

KeyStatus = Literal["present", "missing", "not_required"]


def key_status(env_name: str | None) -> KeyStatus:
    """``not_required`` without a variable name, else ``present`` or ``missing`` as ``read_api_key`` sees it."""
    if env_name is None:
        return "not_required"
    try:
        secret = read_api_key(env_name)
    except MissingCredentialError:
        return "missing"
    del secret
    return "present"
