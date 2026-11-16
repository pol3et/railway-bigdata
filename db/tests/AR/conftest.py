"""AR uses a disposable database on the shared Docker server."""

import psycopg
import pytest
from infra.containers.test_support import migrated_test_database


@pytest.fixture(scope="session")
def database_url():
    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        yield url


@pytest.fixture
def db(database_url):
    with psycopg.connect(database_url) as db:
        yield db
        db.rollback()
