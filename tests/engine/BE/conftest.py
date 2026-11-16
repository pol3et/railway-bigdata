"""Isolated databases on the shared PostgreSQL server; synthetic data only."""
import sys
from pathlib import Path
import psycopg
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from infra.containers.test_support import migrated_test_database
from tests.engine.W.helpers import Harness

@pytest.fixture(scope='session')
def database_url():
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        yield url

@pytest.fixture
def h(database_url):
    with psycopg.connect(database_url, autocommit=True) as db, db.transaction(force_rollback=True):
        yield Harness(db)


@pytest.fixture
def live_database_url():
    """Live snapshots commit, so each case needs its own database and raw root."""
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        yield url
