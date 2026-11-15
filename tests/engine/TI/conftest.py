import sys
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests/engine"))

from infra.containers.test_support import migrated_test_database
from railway_engine.acquisition.projects import registry


@pytest.fixture
def database_url():
    with migrated_test_database(None, "postgresql://postgres@127.0.0.1:55430/postgres") as url:
        yield url


@pytest.fixture
def db(database_url):
    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as connection:
        registry.install(connection)
        yield connection


@pytest.fixture
def calc(database_url):
    from railway_engine.calculations import Executor

    with psycopg.connect(database_url, autocommit=True) as connection:
        connection.execute("SET ROLE rail_step_runner")
        yield Executor(connection)
