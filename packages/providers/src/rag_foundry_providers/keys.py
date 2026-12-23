"""Provider key lookup port: resolve from a store first, then let adapters read env; no vendor SDK."""

from collections.abc import Mapping
from typing import Protocol

from pydantic import SecretStr


class KeySource(Protocol):
    """Provide an endpoint key when one is available."""

    def key_for(self, endpoint_id: str) -> SecretStr | None: ...


class MappingKeySource:
    """An in-memory key source that keeps its own copy of endpoint mappings."""

    def __init__(self, mapping: Mapping[str, SecretStr]) -> None:
        self._mapping = dict(mapping)

    def key_for(self, endpoint_id: str) -> SecretStr | None:
        return self._mapping.get(endpoint_id)

    def __repr__(self) -> str:
        return f"MappingKeySource(endpoint_ids={tuple(self._mapping)})"


NO_KEYS: KeySource = MappingKeySource({})
