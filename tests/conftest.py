"""Automated tests must never reach real Telegram or NaraRouter services."""

import socket

import pytest


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    original_connect = socket.socket.connect

    def denied(sock, address):
        # Windows asyncio creates its internal wakeup socket pair over loopback.
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
            return original_connect(sock, address)
        raise AssertionError("Real network access is forbidden in automated tests")

    monkeypatch.setattr(socket.socket, "connect", denied)
