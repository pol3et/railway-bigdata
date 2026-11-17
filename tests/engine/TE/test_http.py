from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import importlib.util

import psycopg
from fastapi.testclient import TestClient

from test_snapshot import expiry

HEADERS={"accept":"application/json, text/event-stream", "mcp-protocol-version":"2025-11-25"}


def test_transport_cancels_active_database_work(db, ctx):
    assert importlib.util.find_spec("railway_engine.tools.evidence.http"), "TE HTTP missing"
    from railway_engine.tools.evidence.http import create_app
    from railway_engine.tools.evidence.service import EvidenceTools
    entered=Event()
    class SlowEvidence(EvidenceTools):
        def call(self, name, args, context):
            entered.set()
            self.connection.execute("SELECT pg_sleep(20)")
            raise AssertionError("cancel did not interrupt SQL")
    @contextmanager
    def provider():
        with psycopg.connect(db.info.dsn, autocommit=True) as conn, conn.transaction():
            yield SlowEvidence(conn)
    with TestClient(create_app(provider)) as client, ThreadPoolExecutor() as pool:
        pending=pool.submit(client.post,"/mcp",headers=HEADERS,json={"jsonrpc":"2.0","id":"slow","method":"tools/call",
            "params":{"name":"stats_query","arguments":{},"_meta":{"railway/context":ctx,"railway/turn":{"expires_at":expiry()}}}})
        assert entered.wait(2)
        cancelled=client.post("/mcp",headers=HEADERS,json={"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":"slow"}})
        assert cancelled.status_code == 202
        assert pending.result(timeout=2).status_code == 202


def test_provider_close_runs_on_shutdown():
    from railway_engine.tools.evidence.http import create_app
    closed = []

    @contextmanager
    def provider():
        yield None
    provider.close = lambda: closed.append(True)
    with TestClient(create_app(provider)):
        assert closed == []
    assert closed == [True]
