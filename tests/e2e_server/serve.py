"""Local E2E API server: real FastAPI app, in-memory storage, fake models (P11.8-01).

Test-only. Run: E2E_ADMIN_PASSWORD=... uv run python tests/e2e_server/serve.py --port 8765
Binds to loopback only. The password is read from the environment and never printed or logged.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import secrets
import shutil
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _rel in ("tests/answering", "tests/indexing", "tests/ingestion"):
    _p = str(_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

import uvicorn  # noqa: E402
from _fixture import DISTRACTORS, FACT_AR, FACT_EN  # noqa: E402
from _lexical_embedder import LexicalTestEmbedder  # noqa: E402
from _scripted_chat import ScriptedChatModel  # noqa: E402
from _templates import seeded_prompt_store  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from pydantic import SecretStr  # noqa: E402
from rag_foundry_answering.runner import LocalRunner  # noqa: E402
from rag_foundry_api.container import AppContainer  # noqa: E402
from rag_foundry_api.main import create_app  # noqa: E402
from rag_foundry_api.passwords import PasswordService  # noqa: E402
from rag_foundry_api.run_hub import RunHub  # noqa: E402
from rag_foundry_api.sessions import JwtSessionAuthenticator  # noqa: E402
from rag_foundry_api.tokens import TokenAuthenticator  # noqa: E402
from rag_foundry_chunking import RecursiveChunker, RecursiveConfig  # noqa: E402
from rag_foundry_core.settings import Settings  # noqa: E402
from rag_foundry_domain import LOCAL_DEV_SCOPE  # noqa: E402
from rag_foundry_domain.documents import new_id  # noqa: E402
from rag_foundry_domain.index_testing import InMemoryIndexRepository  # noqa: E402
from rag_foundry_domain.runtime_settings import AnswerSettings, RuntimeSettings  # noqa: E402
from rag_foundry_domain.testing import InMemoryDocumentRepository, InMemoryExtractionRepository  # noqa: E402
from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory  # noqa: E402
from rag_foundry_domain.users import User  # noqa: E402
from rag_foundry_indexing import IndexService  # noqa: E402
from rag_foundry_ingestion.anchor_service import AnchorService  # noqa: E402
from rag_foundry_ingestion.extract import EXTRACTORS, ExtractionLimits  # noqa: E402
from rag_foundry_ingestion.extraction import ExtractionService  # noqa: E402
from rag_foundry_ingestion.intake import IntakeService  # noqa: E402
from rag_foundry_providers.fake import FakeChatModel  # noqa: E402
from rag_foundry_providers.ledger import RecordingChatModel, RecordingEmbeddingModel  # noqa: E402
from rag_foundry_providers.messages import ChatChunk  # noqa: E402
from rag_foundry_storage import LocalObjectStore  # noqa: E402

LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
PASSWORD_ENV = "E2E_ADMIN_PASSWORD"
ADMIN_USERNAME = "e2e-admin"
SCOPE = LOCAL_DEV_SCOPE  # the project id the web build uses by default (apps/web/src/config.ts)

_EN_DOC = "# Field notes\n\n" + "\n\n".join((FACT_EN, *DISTRACTORS[:4]))
_AR_DOC = "# Notes AR\n\n" + "\n\n".join((FACT_AR, *DISTRACTORS[8:12]))
_EVIDENCE = re.compile(r"<<<EVIDENCE (S\d+) ([0-9a-f]{16})>>>\n(.*?)\n<<<END \1 \2>>>", re.DOTALL)


class _Stream:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        yield self._data


def _responder(request):
    """Cite the retrieved fact (Arabic one if the question is Arabic); else report insufficient evidence."""
    user = next(m.content for m in request.messages if m.role == "user")
    blocks = [(m.group(1), m.group(3)) for m in _EVIDENCE.finditer(user)]
    asked = _EVIDENCE.sub("", user)  # the question and instructions, without the evidence blocks
    arabic = any("؀" <= c <= "ۿ" for c in asked)
    for fact in (FACT_AR, FACT_EN) if arabic else (FACT_EN, FACT_AR):
        for marker, body in blocks:
            if fact in body:
                return f"{fact} [{marker}]", "stop"
    return "INSUFFICIENT_EVIDENCE", "stop"


class StreamingFakeChat(ScriptedChatModel):
    """Streams the scripted answer in small pieces; usage comes from the fake profile (no invented prices)."""

    async def stream(self, request):
        self.requests.append(request)
        text, finish_reason = self.responder(request)
        usage = (await FakeChatModel(self.profile).complete(request)).usage
        size = 8
        pieces = [text[i : i + size] for i in range(0, len(text), size)] or [""]
        for piece in pieces[:-1]:
            yield ChatChunk(delta=piece)
            await asyncio.sleep(0.01)
        yield ChatChunk(delta=pieces[-1], usage=usage, finish_reason=finish_reason)


async def _seed_user(uow, password: str) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    user = User(
        id=new_id(),
        tenant_id=SCOPE.tenant_id,
        username=ADMIN_USERNAME,
        display_name="E2E Admin",
        password_hash=PasswordService().hash(password),
        role="admin",
        project_ids=(SCOPE.project_id,),
        created_by="e2e-server",
        created_at=now,
        password_changed_at=now,
    )
    async with uow() as unit:
        await unit.users.create(user)
        await unit.commit()


def _make_lifespan(settings: Settings, password: str, info: dict):
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[dict[str, object]]:
        tmp = tempfile.mkdtemp(prefix="ragf-e2e-")
        try:
            store = LocalObjectStore(Path(tmp))
            docs = InMemoryDocumentRepository((SCOPE,))
            views = InMemoryExtractionRepository(docs)
            indexes = InMemoryIndexRepository(views)
            uow = InMemoryUnitOfWorkFactory(
                documents=docs, extractions=views, indexes=indexes, prompts=seeded_prompt_store()
            )
            intake = IntakeService(store, uow, max_bytes=settings.max_upload_bytes)
            anchors = AnchorService(store, uow, provider_namespace="e2e")
            extraction = ExtractionService(store, uow, extractors=EXTRACTORS, limits=ExtractionLimits())
            view_ids = []
            for name, text in (("en.md", _EN_DOC), ("ar.md", _AR_DOC)):
                out = await intake.ingest(SCOPE, _Stream(text.encode()), media_type="text/markdown", filename=name)
                done = await extraction.extract(SCOPE, out.document.id, out.version.id)
                view_ids.append(done.view.id)
            chunker = RecursiveChunker(RecursiveConfig(chunk_size=300, chunk_overlap=40))
            version = await IndexService(store, uow, anchors).build(
                SCOPE, tuple(view_ids), chunker, LexicalTestEmbedder()
            )
            info["index_version_id"] = version.id
            await _seed_user(uow, password)

            chat = StreamingFakeChat(_responder)
            embed = LexicalTestEmbedder()

            def factory(ledger, _budget, _retry, _tokens):
                return RecordingChatModel(chat, ledger), RecordingEmbeddingModel(embed, ledger)

            # The answer gate needs a score floor keyed provider/model/dim; the lexical embedder has none.
            profile = embed.profile
            floor_key = f"{profile.provider}/{profile.model}/{profile.capabilities.embedding_dim}"
            base = RuntimeSettings(answer=AnswerSettings(min_scores={floor_key: 0.0}))
            runner = LocalRunner(uow, anchors, model_factory=factory, base=base)
            container = AppContainer(
                settings,
                intake,
                anchors,
                runner,
                extraction=extraction,
                uow=uow,
                full_text_available=True,
                embedder_factory=lambda ledger, _b, _r: RecordingEmbeddingModel(embed, ledger),
                run_hub=RunHub(uow, runner),
            )
            secret = settings.jwt_secret.get_secret_value()
            app.state.authenticators = (
                TokenAuthenticator(uow),
                JwtSessionAuthenticator(uow, secret, settings.jwt_issuer, settings.jwt_audience),
            )
            yield {"container": container}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    return lifespan


def build_app(password: str, info: dict | None = None) -> FastAPI:
    settings = Settings(
        environment="test",
        auth_mode="tokens",
        jwt_secret=SecretStr(secrets.token_urlsafe(48)),  # random per process, never printed
    )
    app = create_app(settings)
    app.router.lifespan_context = _make_lifespan(settings, password, info if info is not None else {})
    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local E2E API server (in-memory, fake models)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.host not in LOOPBACK:
        print("refused: host must be a loopback address", file=sys.stderr)
        return 2
    password = os.environ.get(PASSWORD_ENV, "")
    if not password:
        print("refused: the admin password environment variable is not set", file=sys.stderr)
        return 2
    app = build_app(password)
    loop = "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"
    print(f"e2e server on http://{args.host}:{args.port} user={ADMIN_USERNAME} project={SCOPE.project_id}", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", loop=loop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
