import os
import shutil
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from infra.containers.test_support import migrated_test_database
from railway_engine.storage import Storage


@pytest.fixture(scope="session")
def database():
    with migrated_test_database(
        {"DA", "DB", "DC", "T", "S", "R", "G", "J", "H", "I"},
        "postgresql://postgres@127.0.0.1:55449/postgres",
    ) as url:
        yield url


@pytest.fixture
def db(database):
    with psycopg.connect(database) as connection:
        connection.execute("SET LOCAL ROLE data_owner")
        yield connection
        connection.rollback()


@pytest.fixture
def store(db):
    marker = Path("<data-drive>/README.md").expanduser()
    assert marker.is_file(), "T9 drive required; no fallback"
    root = marker.parent / "<user>/data/RAILWAY/eng-i" / uuid4().hex
    root.mkdir(parents=True)
    try:
        yield Storage(root, db)
    finally:
        shutil.rmtree(root)


@pytest.fixture
def manifest():
    supplied = os.environ.get("RAIL_LEGACY_MANIFEST")
    reason = "Supply RAIL_LEGACY_MANIFEST pointing to the frozen seed and originals"
    if not supplied:
        pytest.skip(reason)
    path = Path(supplied)
    assert path.is_file(), reason
    return path
