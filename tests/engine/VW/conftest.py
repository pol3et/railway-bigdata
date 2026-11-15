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
        "postgresql://postgres@127.0.0.1:55452/postgres",
    ) as url:
        yield url


@pytest.fixture
def connection(database_url):
    with (
        psycopg.connect(database_url, autocommit=True) as conn,
        conn.transaction(force_rollback=True),
    ):
        yield conn
