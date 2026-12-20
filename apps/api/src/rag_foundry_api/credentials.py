"""Admin API for tenant-scoped provider credentials (ADR-0034 D6)."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Literal

from fastapi import Depends, FastAPI, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from rag_foundry_domain import NotFoundError
from rag_foundry_domain.credentials import CredentialError, CredentialService, StoredCredential
from rag_foundry_providers.adapters._keys import read_api_key
from rag_foundry_providers.errors import MissingCredentialError
from rag_foundry_providers.probe import ProbeStatus, probe_endpoint

from rag_foundry_api.approvals import ClockDep
from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import ContainerDep, UowDep
from rag_foundry_api.errors import api_error
from rag_foundry_api.settings_view import origin

_log = logging.getLogger(__name__)
_BASE = "/api/v1/admin/credentials"
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_NOT_FOUND = (404, "not_found", "not found")
_KEY_PATTERN = re.compile(r"[\x21-\x7e]+")
_KEY_ADAPTERS = frozenset({"anthropic", "openai_compatible"})
_TEST_BASE = "/api/v1/admin/provider-endpoints/{endpoint_id}/test"


def get_probe_transport():
    """Dependency seam for tests; production uses httpx's default transport."""
    return None


_PROBE_TRANSPORT_DEP = Depends(get_probe_transport)


class CredentialView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    endpoint_id: str
    has_key: Literal[True] = True
    last4: str | None
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime
    last_test_status: str | None
    last_tested_at: datetime | None


class ProviderEndpointView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint_id: str
    adapter: str
    local: bool
    origin: str | None
    needs_key: bool
    key_source: Literal["store", "env", "missing", "not_required"]
    credential: CredentialView | None


class ProviderKeysView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store_enabled: bool
    endpoints: list[ProviderEndpointView]


class ConnectionTestView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ProbeStatus
    key_source: Literal["body", "store", "env", "none"]
    tested_at: datetime


def _printable_key(value: SecretStr | None) -> SecretStr | None:
    if value is not None and not _KEY_PATTERN.fullmatch(value.get_secret_value()):
        raise ValueError("api_key has invalid characters")
    return value


class TestConnectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: SecretStr | None = Field(default=None, min_length=8, max_length=512)

    key_chars = field_validator("api_key")(_printable_key)


class CreateCredentialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=80)
    api_key: SecretStr = Field(min_length=8, max_length=512)

    key_chars = field_validator("api_key")(_printable_key)


class PatchCredentialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    api_key: SecretStr | None = Field(default=None, min_length=8, max_length=512)

    key_chars = field_validator("api_key")(_printable_key)


def _require_admin(auth) -> None:
    if "admin" not in auth.roles:
        raise api_error(403, "admin_required", "admin role required")


def _factory(uow):
    if uow is None:
        raise api_error(503, "storage_unavailable", "storage is not configured")
    return uow


def _service(container) -> CredentialService:
    service = getattr(container, "credentials", None) if container is not None else None
    if service is None:
        raise api_error(503, "key_store_disabled", "provider key store is disabled")
    return service


def _credential(row: StoredCredential | None) -> CredentialView | None:
    if row is None:
        return None
    return CredentialView(
        id=row.id,
        name=row.name,
        endpoint_id=row.endpoint_id,
        last4=row.last4,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_by=row.updated_by,
        updated_at=row.updated_at,
        last_test_status=row.last_test_status,
        last_tested_at=row.last_tested_at,
    )


async def list_credentials(auth: Auth, container: ContainerDep, uow: UowDep, response: Response) -> ProviderKeysView:
    _require_admin(auth)
    _no_store(response)
    current = container
    config = current.providers_config if current is not None and current.providers_file == "loaded" else None
    service = getattr(current, "credentials", None) if current is not None else None
    store_enabled = service is not None
    rows: dict[str, StoredCredential] = {}
    if store_enabled and uow is not None:
        async with uow(read_only=True) as unit:
            rows = {row.endpoint_id: row for row in await unit.credentials.list(auth.tenant_id)}
    endpoints: list[ProviderEndpointView] = []
    for endpoint in config.endpoints if config is not None else ():
        needs_key = endpoint.adapter in _KEY_ADAPTERS
        row = rows.get(endpoint.id)
        if not needs_key:
            source = "not_required"
        elif row is not None:
            source = "store"
        elif endpoint.api_key_env and _env_key_present(endpoint.api_key_env):
            source = "env"
        else:
            source = "missing"
        endpoints.append(
            ProviderEndpointView(
                endpoint_id=endpoint.id,
                adapter=endpoint.adapter,
                local=endpoint.local,
                origin=origin(endpoint.base_url),
                needs_key=needs_key,
                key_source=source,
                credential=_credential(row),
            )
        )
    return ProviderKeysView(store_enabled=store_enabled, endpoints=endpoints)


def _env_key_present(name: str) -> bool:
    from rag_foundry_providers.key_status import key_status

    return key_status(name) == "configured"


def _allowed_endpoint(container, endpoint_id: str) -> bool:
    config = container.providers_config if container is not None and container.providers_file == "loaded" else None
    return bool(config and any(e.id == endpoint_id and e.adapter in _KEY_ADAPTERS for e in config.endpoints))


async def test_connection(
    endpoint_id: str,
    auth: Auth,
    container: ContainerDep,
    uow: UowDep,
    clock: ClockDep,
    response: Response,
    body: TestConnectionRequest | None = None,
    transport=_PROBE_TRANSPORT_DEP,
) -> ConnectionTestView:
    _require_admin(auth)
    _no_store(response)
    config = container.providers_config if container is not None and container.providers_file == "loaded" else None
    endpoint = next((item for item in config.endpoints if item.id == endpoint_id), None) if config else None
    if endpoint is None:
        raise api_error(404, "endpoint_unknown", "provider endpoint not found")

    now = clock().replace(microsecond=0)
    api_key = body.api_key if body is not None else None
    key_source: Literal["body", "store", "env", "none"] = "body" if api_key is not None else "none"
    credential_id: str | None = None
    service = getattr(container, "credentials", None) if container is not None else None
    if api_key is None and service is not None:
        factory = _factory(uow)
        try:
            async with factory(read_only=True) as unit:
                try:
                    row = await unit.credentials.get_for_endpoint(auth.tenant_id, endpoint_id)
                    keys = await service.resolve(unit, auth.tenant_id, (endpoint_id,))
                    api_key = keys[endpoint_id]
                    credential_id = row.id
                    key_source = "store"
                except NotFoundError:
                    pass
        except CredentialError as exc:
            if exc.code == "credential_unavailable":
                raise api_error(409, "credential_unavailable", "stored credential is unavailable") from None
            raise

    if api_key is None and endpoint.api_key_env:
        try:
            api_key = read_api_key(endpoint.api_key_env)
            key_source = "env"
        except MissingCredentialError:
            api_key = None
            key_source = "none"

    result = await probe_endpoint(endpoint, api_key, transport=transport)
    if credential_id is not None:
        factory = _factory(uow)
        async with factory() as unit:
            await service.record_test(unit, auth.tenant_id, credential_id, result.status, auth.actor_id, now)
            await unit.commit()
    return ConnectionTestView(status=result.status, key_source=key_source, tested_at=now)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


async def create_credential(
    body: CreateCredentialRequest,
    auth: Auth,
    container: ContainerDep,
    uow: UowDep,
    clock: ClockDep,
    response: Response,
) -> CredentialView:
    _require_admin(auth)
    current = container
    factory = _factory(uow)
    service = _service(current)
    if not _allowed_endpoint(current, body.endpoint_id):
        raise api_error(422, "endpoint_not_allowed", "endpoint does not accept a provider key")
    now = clock().replace(microsecond=0)
    try:
        async with factory() as unit:
            try:
                row = await service.create(
                    unit, auth.tenant_id, body.endpoint_id, body.name, body.api_key, auth.actor_id, now
                )
            except CredentialError as exc:
                if exc.code == "endpoint_taken":
                    raise api_error(409, "endpoint_taken", "endpoint already has a key") from None
                raise api_error(422, "validation_error", "request validation failed") from None
            await unit.commit()
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    _log.info("credential_created credential=%s endpoint=%s", row.id, row.endpoint_id)
    _no_store(response)
    return _credential(row)


async def patch_credential(
    credential_id: str,
    body: PatchCredentialRequest,
    auth: Auth,
    container: ContainerDep,
    uow: UowDep,
    clock: ClockDep,
    response: Response,
) -> CredentialView:
    _require_admin(auth)
    current = container
    factory = _factory(uow)
    service = _service(current)
    if not _ID.fullmatch(credential_id):
        raise api_error(*_NOT_FOUND)
    if "name" not in body.model_fields_set and "api_key" not in body.model_fields_set:
        raise api_error(422, "validation_error", "request validation failed")
    now = clock().replace(microsecond=0)
    try:
        async with factory() as unit:
            before = await unit.credentials.get(auth.tenant_id, credential_id)
            if body.api_key is not None and not _allowed_endpoint(current, before.endpoint_id):
                raise api_error(422, "endpoint_not_allowed", "endpoint does not accept a provider key")
            try:
                if body.api_key is not None:
                    row = await service.replace_key(
                        unit, auth.tenant_id, credential_id, body.api_key, auth.actor_id, now
                    )
                    if body.name is not None:
                        row = await service.rename(unit, auth.tenant_id, credential_id, body.name, auth.actor_id, now)
                else:
                    row = await service.rename(unit, auth.tenant_id, credential_id, body.name, auth.actor_id, now)
            except CredentialError:
                raise api_error(422, "validation_error", "request validation failed") from None
            await unit.commit()
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    _log.info("credential_updated credential=%s endpoint=%s", row.id, row.endpoint_id)
    _no_store(response)
    return _credential(row)


async def delete_credential(
    credential_id: str,
    auth: Auth,
    container: ContainerDep,
    uow: UowDep,
    clock: ClockDep,
    response: Response,
) -> Response:
    _require_admin(auth)
    factory = _factory(uow)
    service = _service(container)
    if not _ID.fullmatch(credential_id):
        raise api_error(*_NOT_FOUND)
    now = clock().replace(microsecond=0)
    try:
        async with factory() as unit:
            row = await unit.credentials.get(auth.tenant_id, credential_id)
            await service.delete(unit, auth.tenant_id, credential_id, auth.actor_id, now)
            await unit.commit()
    except NotFoundError:
        raise api_error(*_NOT_FOUND) from None
    _log.info("credential_deleted credential=%s endpoint=%s", row.id, row.endpoint_id)
    response.status_code = 204
    _no_store(response)
    return response


def register_credentials_routes(app: FastAPI) -> None:
    app.add_api_route(_TEST_BASE, test_connection, methods=["POST"], response_model=ConnectionTestView)
    app.add_api_route(_BASE, list_credentials, methods=["GET"], response_model=ProviderKeysView)
    app.add_api_route(_BASE, create_credential, methods=["POST"], response_model=CredentialView, status_code=201)
    app.add_api_route(_BASE + "/{credential_id}", patch_credential, methods=["PATCH"], response_model=CredentialView)
    app.add_api_route(
        _BASE + "/{credential_id}", delete_credential, methods=["DELETE"], status_code=204, response_class=Response
    )
