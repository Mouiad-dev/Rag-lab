"""Read-only provider and model settings view. Key status only; no key value, env value or URL path."""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict
from rag_foundry_providers.adapters.ollama import ollama_chat_profile, ollama_embedding_profile
from rag_foundry_providers.capabilities import Capabilities, ModelProfile
from rag_foundry_providers.key_status import KeyStatus, key_status

from rag_foundry_api.auth import Auth
from rag_foundry_api.deps import ContainerDep, SettingsDep


def origin(url: str | None) -> str | None:
    """``scheme://host[:port]`` without path, user info or query; None when absent or unparsable."""
    if not url:
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if not parts.scheme or not host:
        return None
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}" + (f":{port}" if port is not None else "")


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: str
    provider: str
    model: str
    local: bool
    capabilities: Capabilities
    origin: str | None
    used_by: list[str]
    key_status: Literal["not_required"]
    # Set for the optional local reranker only: whether the folder and packages are present.
    available: bool | None = None


class EndpointView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    adapter: str
    local: bool
    origin: str | None
    api_key_env: str | None
    key_status: KeyStatus


class ProfileView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    provider: str
    model: str
    kind: str
    capabilities: Capabilities


class ProvidersFileView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["unset", "loaded", "invalid"]
    used_by: list[str]
    note: str
    endpoints: list[EndpointView]
    profiles: list[ProfileView]
    stages: dict[str, str]


class ProviderSettingsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_status_scope: Literal["api_process"]
    api_models: list[ApiModel]
    providers_file: ProvidersFileView


def _api_model(profile: ModelProfile, url_origin: str | None) -> ApiModel:
    return ApiModel(
        id=profile.id,
        kind=profile.kind.value,
        provider=profile.provider,
        model=profile.model,
        local=profile.capabilities.local,
        capabilities=profile.capabilities,
        origin=url_origin,
        used_by=["runs", "retrieval_preview"],
        key_status="not_required",
    )


async def get_provider_settings(project_id: str, auth: Auth, settings: SettingsDep, container: ContainerDep):
    auth.scope_for(project_id)
    ollama_origin = origin(settings.ollama_base_url)
    api_models = [
        _api_model(ollama_chat_profile(), ollama_origin),
        _api_model(ollama_embedding_profile(), ollama_origin),
    ]
    if settings.rerank_model_dir is not None:
        # Folder name only; the parent path is never returned.
        api_models.append(
            ApiModel(
                id="r19-cross-encoder",
                kind="reranker",
                provider="sentence-transformers",
                model=settings.rerank_model_dir.name,
                local=True,
                capabilities=Capabilities(local=True),
                origin=None,
                used_by=["retrieval_preview"],
                key_status="not_required",
                available=bool(container and container.reranker_available),
            )
        )
    status = container.providers_file if container else "unset"
    config = container.providers_config if container else None
    endpoints: list[EndpointView] = []
    profiles: list[ProfileView] = []
    stages: dict[str, str] = {}
    if status == "loaded" and config is not None:
        endpoints = [
            EndpointView(
                id=e.id,
                adapter=e.adapter,
                local=e.local,
                origin=origin(e.base_url),
                api_key_env=e.api_key_env,
                key_status=key_status(e.api_key_env),
            )
            for e in config.endpoints
        ]
        profiles = [
            ProfileView(id=p.id, provider=p.provider, model=p.model, kind=p.kind.value, capabilities=p.capabilities)
            for p in config.profiles
        ]
        stages = dict(config.stages)
    return ProviderSettingsResponse(
        key_status_scope="api_process",
        api_models=api_models,
        providers_file=ProvidersFileView(
            status=status,
            used_by=["worker_jobs"],
            note="The API run path does not read this file today; it is used by worker jobs only.",
            endpoints=endpoints,
            profiles=profiles,
            stages=stages,
        ),
    )


def register_settings_view_routes(app: FastAPI) -> None:
    app.add_api_route(
        "/api/v1/projects/{project_id}/settings/providers",
        get_provider_settings,
        methods=["GET"],
        response_model=ProviderSettingsResponse,
    )
