"""Acquisition unit tests are offline; DB tests live under db/tests/A."""
import socket

import pytest


@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError('Acquisition unit tests must not open sockets')
    monkeypatch.setattr(socket, 'socket', denied)
    monkeypatch.setattr(socket, 'create_connection', denied)
    monkeypatch.setattr(socket, 'getaddrinfo', denied)
