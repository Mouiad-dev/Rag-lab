"""Strict executable configuration for the tech scout."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class ScoutConfigError(ValueError):
    """Configuration error with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ScoutBudget(_StrictModel):
    max_usd_per_run: Decimal = Field(ge=Decimal("0"))
    max_input_tokens_per_run: int = Field(ge=0)
    max_output_tokens_per_run: int = Field(ge=0)
    max_fetched_items: int = Field(ge=0)
    max_llm_triaged_items: int = Field(ge=0)
    max_proposals: int = Field(ge=0)


class ArxivSources(_StrictModel):
    categories: tuple[str, ...]
    query_terms: tuple[str, ...]
    lookback_days: int = Field(ge=1)
    min_request_interval_seconds: int = Field(ge=0)


class GithubSources(_StrictModel):
    topics: tuple[str, ...]
    min_stars: int = Field(ge=0)
    lookback_days: int = Field(ge=1)
    min_request_interval_seconds: int = Field(default=6, ge=0)


class FeedSources(_StrictModel):
    allowlist: tuple[str, ...]


class ScoutSources(_StrictModel):
    arxiv: ArxivSources
    github: GithubSources
    feeds: FeedSources


class DedupConfig(_StrictModel):
    keys: tuple[Literal["canonical_url", "arxiv_id", "doi", "github_repo", "title_hash"], ...]
    near_duplicate_similarity: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    compare_against: tuple[Literal["catalogue", "previous_findings", "rejected"], ...]


class OutputConfig(_StrictModel):
    store: Literal["app_database"]
    report_formats: tuple[Literal["markdown", "json"], ...]
    proposal_catalog_status: Literal["proposed"]
    require_citation_per_claim: bool


class ScoutConfig(_StrictModel):
    schema_version: Literal[1]
    enabled: bool
    schedule_cron: str
    timezone: Literal["UTC"]
    mode: Literal["propose_only"]
    model_profile: str | None
    triage_model_profile: str | None
    fallback_without_model: Literal["keyword_digest"]
    budget: ScoutBudget
    sources: ScoutSources
    dedup: DedupConfig
    output: OutputConfig
    allowed_outbound_domains: tuple[str, ...]

    @field_validator("schedule_cron")
    @classmethod
    def _five_cron_fields(cls, value: str) -> str:
        if len(value.split()) != 5:
            raise ValueError("schedule_cron must contain exactly five fields")
        return value

    @field_validator("allowed_outbound_domains")
    @classmethod
    def _lowercase_hosts(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for host in values:
            if host != host.lower() or not host or "/" in host or ":" in host:
                raise ValueError("allowed_outbound_domains must contain lowercase hostnames")
        return values

    @model_validator(mode="after")
    def _triage_profile_unimplemented(self) -> "ScoutConfig":
        if self.triage_model_profile is not None:
            raise ScoutConfigError("triage_profile_not_implemented", "triage_model_profile is not implemented")
        return self

    @model_validator(mode="after")
    def _feed_hosts_allowed(self) -> "ScoutConfig":
        allowed = set(self.allowed_outbound_domains)
        for url in self.sources.feeds.allowlist:
            parsed = urlparse(url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.hostname.lower() not in allowed:
                raise ValueError(
                    "feed_host_not_allowed: feed URLs must be absolute https URLs on allowed_outbound_domains"
                )
        return self


def _tuplify(value: object) -> object:
    if isinstance(value, list):
        return tuple(_tuplify(item) for item in value)
    if isinstance(value, dict):
        return {key: _tuplify(item) for key, item in value.items()}
    return value


def load_scout_config(path: str | Path) -> ScoutConfig:
    """Load config JSON while preserving decimal precision for USD amounts."""
    text = Path(path).read_text(encoding="utf-8")
    try:
        raw = json.loads(text, parse_float=Decimal)
    except ValueError as exc:
        raise ScoutConfigError("config_not_json", "scout config is not valid JSON") from exc
    if not isinstance(raw, dict):
        raise ScoutConfigError("config_not_object", "scout config must be a JSON object")
    if raw.get("triage_model_profile") is not None:
        raise ScoutConfigError("triage_profile_not_implemented", "triage_model_profile is not implemented")
    raw.pop("_note", None)
    try:
        return ScoutConfig.model_validate(_tuplify(raw), strict=True)
    except ScoutConfigError:
        raise
    except ValidationError as exc:
        if any("feed_host_not_allowed" in str(error.get("msg", "")) for error in exc.errors()):
            raise ScoutConfigError(
                "feed_host_not_allowed", "feed URLs must be https on allowed_outbound_domains"
            ) from exc
        raise ValueError(f"invalid scout config: {exc}") from exc
    except Exception as exc:
        raise ValueError(f"invalid scout config: {exc}") from exc
