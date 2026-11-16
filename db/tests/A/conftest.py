import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from infra.containers.test_support import migrated_test_database


@pytest.fixture
def database():
    with migrated_test_database(
        {"DA", "DB", "DC", "T", "S", "G", "R", "J", "TC", "PV"},
        "postgresql://postgres@127.0.0.1:55443/postgres",
    ) as url:
        yield url


@pytest.fixture
def db(database):
    with psycopg.connect(database) as connection:
        yield connection
        connection.rollback()
