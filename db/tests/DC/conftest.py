"""Real DA/DB/DC migrations through P's runner and C's ordered manifest."""

import psycopg
import pytest

from infra.containers.test_support import migrated_test_database


@pytest.fixture(scope="session")
def migrated_database():
    with migrated_test_database(
        {"DA", "DB", "DC"}, "postgresql://postgres@127.0.0.1:55414/postgres",
        through="0016a_scoped_keys.sql"
    ) as url:
        yield url


@pytest.fixture
def db(migrated_database):
    with psycopg.connect(migrated_database, autocommit=False) as conn:
        try:
            yield conn
        finally:
            conn.rollback()
