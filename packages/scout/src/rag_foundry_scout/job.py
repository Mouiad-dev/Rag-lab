"""Shared Tech Scout job contract (type name and payload) for the API and the worker."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, StrictBool

SCOUT_JOB_TYPE = "scout.run"


class ScoutRunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    dry_run: StrictBool
