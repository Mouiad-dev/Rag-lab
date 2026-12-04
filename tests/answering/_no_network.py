"""Block outbound network entry points in answering workflow tests."""

import asyncio
import ipaddress
import socket
from typing import Any

import pytest

_MESSAGE = "network blocked in answering tests"


def _is_loopback(address: Any) -> bool:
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
def network_blocked(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    counter = {"attempts": 0}

    def blocked(*_args: Any, **_kwargs: Any) -> Any:
        counter["attempts"] += 1
        raise RuntimeError(_MESSAGE)

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def guarded_connect(self: socket.socket, address: Any) -> Any:
        if not _is_loopback(address):
            counter["attempts"] += 1
            raise RuntimeError(_MESSAGE)
        return real_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> Any:
        if not _is_loopback(address):
            counter["attempts"] += 1
            raise RuntimeError(_MESSAGE)
        return real_connect_ex(self, address)

    real_create_connection = asyncio.BaseEventLoop.create_connection

    async def guarded_create_connection(
        self: Any, protocol_factory: Any, host: Any = None, port: Any = None, **kw: Any
    ):
        if host is not None and not _is_loopback((host, port)):
            counter["attempts"] += 1
            raise RuntimeError(_MESSAGE)
        return await real_create_connection(self, protocol_factory, host, port, **kw)

    monkeypatch.setattr(asyncio.BaseEventLoop, "create_connection", guarded_create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket, "gethostbyname", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    return counter
