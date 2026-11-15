"""Real merged providers, real manifest runner, isolated PostgreSQL 18 database."""

import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from infra.containers.test_support import migrated_test_database


@pytest.fixture(scope="session")
def database_url():
    with migrated_test_database(
        {"DA", "DB", "DC", "T", "S", "G", "R", "J"},
        "postgresql://postgres@127.0.0.1:55441/postgres",
    ) as url:
        yield url


@pytest.fixture
def connection(database_url):
    with psycopg.connect(database_url, autocommit=True) as conn:
        assert 180000 <= conn.info.server_version < 190000
        conn.execute("SET ROLE rail_step_runner")
        yield conn


@pytest.fixture
def calc(connection):
    # Import inside the fixture so a missing implementation is an explicit failure.
    import railway_engine.calculations as implementation

    assert hasattr(implementation, "Executor"), "lane V Executor is not implemented"
    return implementation.Executor(connection)
