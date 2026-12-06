import asyncio
import ipaddress
import socket
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
for relative in ("tests/answering", "tests/indexing", "tests/ingestion", "tests/tools"):
    path = str(ROOT / relative)
    if path not in sys.path:
        sys.path.insert(0, path)


@pytest.fixture
def world(tmp_path):
    """(scope, anchors, index version, chunk records) over the qa corpus; copied from tests/answering/conftest.py."""
    from _fixture import TEST_CHUNK_SIZE, TEST_OVERLAP
    from _lexical_embedder import LexicalTestEmbedder
    from _qa import corpus_markdown
    from rag_foundry_chunking import RecursiveChunker, RecursiveConfig
    from rag_foundry_domain.index_testing import InMemoryIndexRepository
    from rag_foundry_domain.testing import make_scope
    from rag_foundry_domain.uow_testing import InMemoryUnitOfWorkFactory
    from rag_foundry_indexing import IndexService
    from rag_foundry_ingestion.anchor_service import AnchorService
    from test_extraction_service import ingest, setup

    async def create():
        scope = make_scope()
        extraction, intake, _spy, store, _docs, views, _scope = setup(tmp_path, scope)
        doc_id, version_id = await ingest(
            intake, scope, corpus_markdown().encode("utf-8"), name="qa-notes.md", media="text/markdown"
        )
        view = (await extraction.extract(scope, doc_id, version_id)).view
        index = InMemoryIndexRepository(views)
        anchors = AnchorService(store, InMemoryUnitOfWorkFactory(extractions=views), provider_namespace="test")
        service = IndexService(store, InMemoryUnitOfWorkFactory(extractions=views, indexes=index), anchors)
        chunker = RecursiveChunker(RecursiveConfig(chunk_size=TEST_CHUNK_SIZE, chunk_overlap=TEST_OVERLAP))
        version = await service.build(scope, (view.id,), chunker, LexicalTestEmbedder())
        records = await index.list_chunks(scope, version.id, offset=0, limit=100)
        return scope, anchors, version, records

    return asyncio.run(create())


# Copied from tests/providers/conftest.py: a test helper, not a security boundary.
_MESSAGE = "network blocked in security tests"


def _is_loopback(address: Any) -> bool:
    # AF_UNIX paths are str/bytes; only tuple addresses can leave the host.
    if not isinstance(address, tuple) or not address:
        return True
    host = address[0]
    if isinstance(host, bytes):
        host = host.decode()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError(_MESSAGE)

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def guarded_connect(self: socket.socket, address: Any) -> Any:
        if not _is_loopback(address):
            raise RuntimeError(_MESSAGE)
        return real_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> Any:
        if not _is_loopback(address):
            raise RuntimeError(_MESSAGE)
        return real_connect_ex(self, address)

    real_create_connection = asyncio.BaseEventLoop.create_connection

    async def guarded_create_connection(
        self: Any, protocol_factory: Any, host: Any = None, port: Any = None, **kw: Any
    ):
        if host is not None and not _is_loopback((host, port)):
            raise RuntimeError(_MESSAGE)
        return await real_create_connection(self, protocol_factory, host, port, **kw)

    monkeypatch.setattr(asyncio.BaseEventLoop, "create_connection", guarded_create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket, "gethostbyname", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
