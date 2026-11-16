"""Real DA/DB migrations in a disposable database through P/C's runner."""

import psycopg
import pytest

from infra.containers.test_support import migrated_test_database


@pytest.fixture(scope="session")
def database():
    with migrated_test_database(
        {"DA", "DB"}, "postgresql://postgres@127.0.0.1:55413/postgres",
        through="0013_evaluation.sql"
    ) as url, psycopg.connect(url, autocommit=True) as conn:
        yield conn


@pytest.fixture
def db(database):
    with database.transaction(force_rollback=True):
        yield database
