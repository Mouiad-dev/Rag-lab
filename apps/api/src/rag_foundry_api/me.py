"""``GET /api/v1/auth/me``: who the caller is (ADR-0030). Never returns or echoes the credential."""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict

from rag_foundry_api.auth import Auth


class MeView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor_id: str
    tenant_id: str
    project_ids: list[str]
    mode: Literal["dev", "token", "oidc", "session"]
    roles: list[str]
    must_change_password: bool
    display_name: str | None


async def get_me(auth: Auth) -> MeView:
    return MeView(
        actor_id=auth.actor_id,
        tenant_id=auth.tenant_id,
        project_ids=sorted(auth.project_ids),
        mode=auth.mode,
        roles=sorted(auth.roles),
        must_change_password=auth.must_change_password,
        display_name=auth.display_name,
    )


def register_me_routes(app: FastAPI) -> None:
    app.add_api_route("/api/v1/auth/me", get_me, methods=["GET"], response_model=MeView)
