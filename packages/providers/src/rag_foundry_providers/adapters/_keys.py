"""API key reading shared by the HTTP adapters.

The key is read only from the environment and held as SecretStr. Errors name the variable,
never the value.
"""

import os
import re

from pydantic import SecretStr

from rag_foundry_providers.errors import MissingCredentialError

_KEY_CHARS = re.compile(r"[!-~]+")


def read_api_key(env_var: str = "ANTHROPIC_API_KEY") -> SecretStr:
    """Read the key from os.environ at call time.

    Empty, whitespace-only or malformed values (anything but printable ASCII without spaces
    after strip) raise MissingCredentialError naming only the variable, never the value.
    """
    return check_api_key(SecretStr(os.environ.get(env_var, "").strip()), env_var)


def check_api_key(value: SecretStr, label: str) -> SecretStr:
    """Validate and normalize a supplied key without including it in any error."""
    raw = value.get_secret_value().strip()
    if not raw or _KEY_CHARS.fullmatch(raw) is None:
        raise MissingCredentialError(label)
    return SecretStr(raw)
