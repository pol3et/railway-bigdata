"""Isolated real-provider database fixtures for B."""

from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from railway_engine.acquisition.projects import registry

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def database():
    import sys

    sys.path.insert(0, str(ROOT))
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        {"DA", "DB", "DC", "T", "S", "R", "G", "J", "TC", "PV"},
        "postgresql://postgres@127.0.0.1:55444/postgres",
    ) as url:
        yield url


@pytest.fixture
def db(database):
    with psycopg.connect(database, autocommit=True, row_factory=dict_row) as connection:
        registry.install(connection)
        yield connection
