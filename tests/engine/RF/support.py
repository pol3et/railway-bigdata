"""Recorded response bytes and the only permitted transport substitutions."""

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import socket
from unittest.mock import patch

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures/RF"


def fixture_inputs(dataset="rail_pa_total"):
    recording = json.loads((FIXTURES / "responses.json").read_text())
    result = {}
    for entry in recording["files"]:
        if entry["dataset"] == dataset:
            body = (FIXTURES / entry["file"]).read_bytes()
            assert hashlib.sha256(body).hexdigest() == entry["sha256"]
            result[entry["role"]] = body
    return result


@contextmanager
def blocked_sockets():
    def blocked(*args, **kwargs):
        raise AssertionError("RF tests forbid network sockets")

    # libpq's C connection to the assigned local PostgreSQL is not HTTP transport.
    class NoSocket(socket.socket):
        def __new__(cls, *args, **kwargs):
            blocked()

    with patch.object(socket, "socket", NoSocket), patch.object(socket, "create_connection", blocked), patch.object(socket, "getaddrinfo", blocked):
        yield
