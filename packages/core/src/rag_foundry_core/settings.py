"""Typed, strict configuration for RAG Foundry.

Sources: init arguments, ``RAG_FOUNDRY_*`` process environment variables and an
optional env file passed explicitly via ``load_settings(env_file=...)``.

Secrets: any future secret must be a ``pydantic.SecretStr`` field read from the
environment or a secret store, and must never get a default value.

Unknown keys: ``extra="forbid"`` rejects unknown init arguments and unknown keys
in an env file (both tested). Pydantic ignores unknown ``RAG_FOUNDRY_*`` process
environment variables, so ``load_settings()`` checks them itself and raises
``ValueError`` listing only the unknown names (never values). Constructing
``Settings()`` directly does not perform this process-env check.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RAG_FOUNDRY_",
        env_file=None,
        extra="forbid",
        frozen=True,
        # Pydantic echoes rejected input in ValidationError text; hide it so a URL with user info is not leaked.
        hide_input_in_errors=True,
    )

    environment: Literal["dev", "test", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    api_host: str = "127.0.0.1"
    api_port: int = Field(8000, ge=1, le=65535)
    worker_poll_seconds: float = Field(5.0, gt=0)
    # Not a secret: a plain str. URL user info, query and fragment are rejected so no credential can hide here.
    ollama_base_url: str = "http://127.0.0.1:11434"

    # ADR-0009 D4 and D6.
    object_store_root: Path = Path("var/objects")
    test_sets_dir: Path | None = Field(
        None,
        validation_alias=AliasChoices("RAG_FOUNDRY_TEST_SETS_DIR", "test_sets_dir"),
    )
    max_upload_bytes: int = Field(100 * 1024 * 1024, ge=1, le=1024**3)
    # Usage rows older than this many days are removed by `rag-foundry-usage purge` (never by a schedule).
    usage_retention_days: int = Field(400, ge=30, le=3650)
    provider_namespace: str = "rag-foundry-local"
    runtime_config_path: Path | None = None
    scout_config_path: Path | None = None
    providers_config_path: Path | None = None
    scout_schedule_enabled: bool = Field(
        True,
        validation_alias=AliasChoices("RAG_FOUNDRY_SCOUT_SCHEDULE", "scout_schedule_enabled"),
    )
    # None: fall back to the repo-relative config/techniques.json when it exists (source checkout only).
    techniques_catalogue_path: Path | None = Field(
        None,
        validation_alias=AliasChoices("RAG_FOUNDRY_TECHNIQUES_CATALOGUE", "techniques_catalogue_path"),
    )
    # Local cross-encoder model folder for R19. Never logged or returned; only its folder name is shown.
    rerank_model_dir: Path | None = Field(
        None,
        validation_alias=AliasChoices("RAG_RERANK_MODEL_DIR", "rerank_model_dir"),
    )

    # ADR-0009 D2. A secret: never logged or echoed. Only the psycopg 3 SQLAlchemy dialect is accepted.
    database_url: SecretStr | None = None

    # Secret, never logged. Optional: raises the GitHub search rate limit for Tech Scout.
    github_token: SecretStr | None = Field(
        None,
        validation_alias=AliasChoices("GITHUB_TOKEN", "RAG_FOUNDRY_GITHUB_TOKEN", "github_token"),
    )

    # ADR-0030 D4. Tokens by default. "dev" must be explicit and is refused with environment=prod.
    auth_mode: Literal["dev", "tokens"] = "tokens"

    # ADR-0030 OIDC (optional, needs the rag-foundry-api[oidc] extra). All of issuer, audience, jwks url and mapping
    # file are set together or not at all. None of these is a secret.
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    oidc_mapping_file: Path | None = None
    oidc_algorithms: tuple[str, ...] = ("RS256", "ES256")

    # ADR-0033 D3. Optional local session signing key; never logged or echoed.
    jwt_secret: SecretStr | None = None
    jwt_issuer: str = "rag-foundry"
    jwt_audience: str = "rag-foundry-api"

    # ADR-0034 D3. Optional AES-256-GCM keyring, supplied only by env/secret store.
    secrets_key: SecretStr | None = None
    secrets_key_id: str = "k1"
    secrets_previous_keys: SecretStr | None = None

    job_engine: Literal["postgres", "temporal"] = "postgres"
    temporal_address: str | None = None

    # ADR-0025. "none": no sandbox, jobs that need one fail closed. "docker": per-run ContainerSandbox.
    sandbox_backend: Literal["none", "docker"] = "none"
    # Container image pinned by digest (name@sha256:<64 hex>). Not a secret, but never logged.
    sandbox_image: str | None = None
    sandbox_root: Path = Path("var/sandbox")

    @model_validator(mode="after")
    def _validate_auth_mode(self) -> Settings:
        if self.environment == "prod" and self.auth_mode == "dev":
            raise ValueError("auth_mode dev is not allowed in prod")
        return self

    @model_validator(mode="after")
    def _validate_oidc_together(self) -> Settings:
        values = (self.oidc_issuer, self.oidc_audience, self.oidc_jwks_url, self.oidc_mapping_file)
        if any(v is not None for v in values) and any(v is None for v in values):
            raise ValueError("oidc_issuer, oidc_audience, oidc_jwks_url and oidc_mapping_file must be set together")
        return self

    @model_validator(mode="after")
    def _validate_sandbox_backend(self) -> Settings:
        if self.sandbox_backend == "docker" and self.sandbox_image is None:
            raise ValueError("sandbox_backend docker requires sandbox_image")
        return self

    @field_validator("sandbox_image")
    @classmethod
    def _validate_sandbox_image(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in value) or (
            re.fullmatch(r".+@sha256:[0-9a-f]{64}", value) is None
        ):
            raise ValueError("sandbox_image must be pinned by digest (name@sha256:<64 hex>)")
        return value

    @field_validator("oidc_issuer", "oidc_audience")
    @classmethod
    def _validate_oidc_text(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if not value or any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in value):
            raise ValueError("oidc issuer and audience must be non-empty without whitespace or control characters")
        return value

    @field_validator("oidc_jwks_url")
    @classmethod
    def _validate_oidc_jwks_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in value):
            raise ValueError("oidc_jwks_url must not contain whitespace or control characters")
        parts = urlsplit(value)
        try:
            _ = parts.port
        except ValueError:
            raise ValueError("oidc_jwks_url has an invalid port") from None
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("oidc_jwks_url must be an https URL with a host")
        if parts.username is not None or parts.password is not None or "@" in parts.netloc:
            raise ValueError("oidc_jwks_url must not contain user info")
        if "#" in value:
            raise ValueError("oidc_jwks_url must not contain a fragment")
        return value

    @field_validator("oidc_algorithms")
    @classmethod
    def _validate_oidc_algorithms(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError("oidc_algorithms must not be empty")
        for alg in value:
            upper = alg.upper()
            if upper == "NONE" or upper.startswith("HS") or not alg.isascii() or not alg.isalnum():
                raise ValueError("oidc_algorithms must not contain none or HS* algorithms")
        return value

    @field_validator("provider_namespace")
    @classmethod
    def _validate_provider_namespace(cls, value: str) -> str:
        if re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", value) is None:
            raise ValueError("provider_namespace has an invalid format")
        return value

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return value
        raw = value.get_secret_value()
        # Messages never include the input: the URL may carry a password.
        if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in raw):
            raise ValueError("database_url must not contain whitespace or control characters")
        if not raw.startswith("postgresql+psycopg://"):
            raise ValueError("database_url must use the postgresql+psycopg:// scheme")
        try:
            parts = urlsplit(raw)
            _ = parts.port
        except ValueError:
            raise ValueError("database_url is not a valid URL") from None
        if not parts.hostname and not parts.query:
            raise ValueError("database_url must name a host")
        return value

    @field_validator("jwt_secret")
    @classmethod
    def _validate_jwt_secret(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value().encode("utf-8")) < 32:
            raise ValueError("jwt_secret must contain at least 32 UTF-8 bytes")
        return value

    @field_validator("secrets_key", mode="before")
    @classmethod
    def _empty_secrets_key_is_unset(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("secrets_key")
    @classmethod
    def _validate_secrets_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return value
        try:
            raw = value.get_secret_value().encode("ascii")
            decoded = base64.b64decode(raw + b"=" * (-len(raw) % 4), altchars=b"-_", validate=True)
            if len(decoded) != 32:
                raise ValueError
        except (UnicodeEncodeError, ValueError, binascii.Error):
            raise ValueError("secrets_key must be base64url encoding of 32 bytes") from None
        return value

    @field_validator("secrets_key_id")
    @classmethod
    def _validate_secrets_key_id(cls, value: str) -> str:
        if value == "":
            return "k1"
        if re.fullmatch(r"[a-z0-9-]{1,32}", value) is None:
            raise ValueError("secrets_key_id has an invalid format")
        return value

    @field_validator("secrets_previous_keys", mode="before")
    @classmethod
    def _empty_previous_secrets_are_unset(cls, value: object) -> object:
        return None if value == "" else value

    @model_validator(mode="after")
    def _validate_secrets_previous_keys(self) -> Settings:
        if self.secrets_previous_keys is None:
            return self
        try:
            entries = self.secrets_previous_keys.get_secret_value().split(",")
            seen: set[str] = set()
            for entry in entries:
                key_id, separator, encoded_key = entry.partition(":")
                if not separator or re.fullmatch(r"[a-z0-9-]{1,32}", key_id) is None:
                    raise ValueError
                if key_id in seen or key_id == self.secrets_key_id:
                    raise ValueError
                seen.add(key_id)
                raw = encoded_key.encode("ascii")
                decoded = base64.b64decode(raw + b"=" * (-len(raw) % 4), altchars=b"-_", validate=True)
                if len(decoded) != 32:
                    raise ValueError
        except (UnicodeEncodeError, ValueError, binascii.Error):
            raise ValueError("secrets_previous_keys has an invalid format") from None
        return self

    @field_validator("ollama_base_url")
    @classmethod
    def _validate_ollama_base_url(cls, value: str) -> str:
        # urlsplit silently drops whitespace and control characters; reject them so the
        # stored URL is exactly the URL that was checked.
        if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in value):
            raise ValueError("ollama_base_url must not contain whitespace or control characters")
        parts = urlsplit(value)
        try:
            _ = parts.port
        except ValueError:
            raise ValueError("ollama_base_url has an invalid port") from None
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("ollama_base_url must be an http or https URL with a host")
        if parts.username is not None or parts.password is not None or "@" in parts.netloc:
            raise ValueError("ollama_base_url must not contain user info")
        if "?" in value or "#" in value:
            raise ValueError("ollama_base_url must not contain a query or fragment")
        return value[:-1] if value.endswith("/") else value

    @field_validator("temporal_address")
    @classmethod
    def _validate_temporal_address(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in value):
            raise ValueError("temporal_address must be host:port without whitespace or control characters")
        if "://" in value or "@" in value or any(c in value for c in "/?#"):
            raise ValueError("temporal_address must be host:port without credentials or a scheme")
        try:
            parts = urlsplit(f"//{value}")
            port = parts.port
        except ValueError:
            raise ValueError("temporal_address has an invalid host or port") from None
        if not parts.hostname or port is None or not 1 <= port <= 65535 or parts.path:
            raise ValueError("temporal_address must be a valid host:port")
        return value


def load_settings(env_file: str | None = None) -> Settings:
    """Load settings; ``env_file`` is only read when given explicitly."""
    prefix = Settings.model_config["env_prefix"]
    aliases = {
        alias
        for field in Settings.model_fields.values()
        for alias in (
            field.validation_alias.choices
            if isinstance(field.validation_alias, AliasChoices)
            else (field.validation_alias,)
        )
        if isinstance(alias, str)
    }
    valid_env_names = {f"{prefix}{name}".upper() for name in Settings.model_fields} | {name.upper() for name in aliases}
    unknown = sorted(k for k in os.environ if k.upper().startswith(prefix) and k.upper() not in valid_env_names)
    if unknown:
        raise ValueError(f"Unknown {prefix}* environment variables: {', '.join(unknown)}")
    return Settings(_env_file=env_file)
