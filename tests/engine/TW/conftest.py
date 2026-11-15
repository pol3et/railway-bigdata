"""Real C/P/T/S/V/W providers, isolated PostgreSQL, no production stand-ins."""

import importlib
import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from infra.containers.test_support import migrated_test_database

from .fixtures import Harness

# Live tool guards require a fully migrated task manifest and public K data.
# The older unmanifested Harness remains for explicit legacy widget tests.
from tests.engine.TE.conftest import db, ctx  # noqa: F401


@pytest.fixture
def implementation():
    assert importlib.util.find_spec("railway_engine.tools") is not None, (
        "TW server missing"
    )
    assert importlib.util.find_spec("railway_engine.tools.workspace") is not None, (
        "TW server missing"
    )
    return importlib.import_module("railway_engine.tools.workspace")


@pytest.fixture(scope="session")
def database_url():
    with migrated_test_database(
        {"DA", "DB", "DC", "T", "S", "G", "R", "J"},
        "postgresql://postgres@127.0.0.1:55453/postgres",
    ) as url:
        yield url


@pytest.fixture
def h(database_url):
    with (
        psycopg.connect(database_url, autocommit=True) as conn,
        conn.transaction(force_rollback=True),
    ):
        yield Harness(conn)


@pytest.fixture
def server(implementation, h):
    from railway_engine.widgets.versions import WidgetVersions

    return implementation.WorkspaceTools(WidgetVersions(h.conn))
