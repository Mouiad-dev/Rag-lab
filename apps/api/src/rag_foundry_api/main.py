"""API entrypoint: app factory and ``run()``."""

from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from rag_foundry_core import __version__
from rag_foundry_core.settings import Settings, load_settings
from rag_foundry_domain.runtime_settings import RuntimeSettings, load_runtime_settings_file

from rag_foundry_api.accuracy import register_accuracy_routes
from rag_foundry_api.admin_tokens import register_admin_token_routes
from rag_foundry_api.admin_users import register_admin_user_routes
from rag_foundry_api.anchors import register_anchor_routes
from rag_foundry_api.approvals import register_approval_routes
from rag_foundry_api.auth import Authenticator
from rag_foundry_api.auth_rate_limit import FailedAuthLimiter
from rag_foundry_api.catalogue import register_catalogue_routes
from rag_foundry_api.chunking import register_chunking_routes
from rag_foundry_api.container import open_container
from rag_foundry_api.controls import register_controls_routes
from rag_foundry_api.credentials import register_credentials_routes
from rag_foundry_api.documents import register_document_routes
from rag_foundry_api.errors import register_error_handlers
from rag_foundry_api.experiments import register_experiment_routes
from rag_foundry_api.files import register_files_routes
from rag_foundry_api.limits import UploadSizeLimitMiddleware
from rag_foundry_api.login import register_login_routes
from rag_foundry_api.me import register_me_routes
from rag_foundry_api.oidc import build_oidc_authenticator, oidc_configured
from rag_foundry_api.page_sets import register_page_set_routes
from rag_foundry_api.passwords import PasswordService
from rag_foundry_api.pipeline_status import register_pipeline_status_routes
from rag_foundry_api.pipelines import register_pipeline_routes
from rag_foundry_api.retrieval import register_retrieval_routes
from rag_foundry_api.run_stream import SseDisconnectGuard, register_run_stream_routes, warn_if_multi_process
from rag_foundry_api.runs import register_run_routes
from rag_foundry_api.saved_pipelines import register_saved_pipeline_routes
from rag_foundry_api.scout import register_scout_routes
from rag_foundry_api.settings_view import register_settings_view_routes
from rag_foundry_api.tokens import TokenAuthenticator
from rag_foundry_api.usage import register_usage_routes
from rag_foundry_api.views import register_view_routes

_log = logging.getLogger(__name__)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings if settings is not None else load_settings()
    runtime = (RuntimeSettings(), frozenset())
    if resolved.runtime_config_path is not None:
        runtime = load_runtime_settings_file(resolved.runtime_config_path)

    @asynccontextmanager
    async def lifespan(app_: FastAPI) -> AsyncIterator[dict[str, object]]:
        warn_if_multi_process()
        async with open_container(resolved, runtime) as container:
            # Empty chain (no UoW) fails closed with auth_not_configured.
            chain: list[Authenticator] = []
            if resolved.auth_mode == "tokens":
                if container.uow is not None:
                    chain.append(TokenAuthenticator(container.uow))
                    if resolved.jwt_secret is not None:
                        from rag_foundry_api.sessions import JwtSessionAuthenticator

                        chain.append(
                            JwtSessionAuthenticator(
                                container.uow,
                                resolved.jwt_secret.get_secret_value(),
                                resolved.jwt_issuer,
                                resolved.jwt_audience,
                            )
                        )
                if oidc_configured(resolved):
                    chain.append(build_oidc_authenticator(resolved))  # raises oidc_unavailable without the extra
            app_.state.authenticators = tuple(chain)
            yield {"container": container}

    app = FastAPI(title="RAG Foundry API", version=__version__, lifespan=lifespan)
    app.state.settings = resolved
    app.state.runtime_settings = runtime
    app.state.jwt_secret = resolved.jwt_secret
    app.state.authenticators = ()
    app.state.auth_limiter = FailedAuthLimiter()
    app.state.login_limiter = FailedAuthLimiter()
    app.state.password_service = PasswordService()
    if resolved.auth_mode == "dev" and resolved.api_host not in _LOOPBACK_HOSTS:
        _log.warning("auth dev_mode non_loopback_host")
    register_error_handlers(app)
    app.add_middleware(UploadSizeLimitMiddleware, max_upload_bytes=resolved.max_upload_bytes)
    app.add_middleware(SseDisconnectGuard)
    register_document_routes(app)
    register_files_routes(app)
    register_anchor_routes(app)
    register_page_set_routes(app)
    register_run_routes(app)
    register_run_stream_routes(app)
    register_scout_routes(app)
    register_view_routes(app)
    register_chunking_routes(app)
    register_settings_view_routes(app)
    register_controls_routes(app)
    register_pipeline_routes(app)
    register_pipeline_status_routes(app)
    register_saved_pipeline_routes(app)
    register_experiment_routes(app)
    register_accuracy_routes(app)
    register_usage_routes(app)
    register_approval_routes(app)
    register_retrieval_routes(app)
    register_catalogue_routes(app)
    register_me_routes(app)
    register_login_routes(app)
    register_admin_token_routes(app)
    register_admin_user_routes(app)
    register_credentials_routes(app)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app


def run() -> None:
    s = load_settings()
    # psycopg async cannot run on the Windows ProactorEventLoop; uvicorn accepts an import string as loop factory.
    loop = "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"
    uvicorn.run(create_app(s), host=s.api_host, port=s.api_port, log_level=s.log_level.lower(), loop=loop)
