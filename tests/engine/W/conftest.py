"""Real merged providers on an isolated PostgreSQL 18 database."""

import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from .helpers import Harness

from infra.containers.test_support import migrated_test_database


@pytest.fixture(scope="session")
def database_url():
    with migrated_test_database(
        {"DA", "DB", "DC", "T", "S", "R", "G", "J"}, "postgresql://postgres@127.0.0.1:55446/postgres"
    ) as url:
        yield url


@pytest.fixture
def h(database_url):
    with (
        psycopg.connect(database_url, autocommit=True) as conn,
        conn.transaction(force_rollback=True),
    ):
        assert 180000 <= conn.info.server_version < 190000
        yield Harness(conn)


@pytest.fixture
def service(h):
    import importlib.util

    assert importlib.util.find_spec("railway_engine.widgets") is not None, (
        "W service missing"
    )
    assert importlib.util.find_spec("railway_engine.widgets.versions") is not None, (
        "W service missing"
    )
    from railway_engine.widgets.versions import WidgetVersions

    return WidgetVersions(h.conn)
