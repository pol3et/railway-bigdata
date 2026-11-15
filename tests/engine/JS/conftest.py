import os
from pathlib import Path

import pytest
from infra.containers.test_support import migrated_test_database
from railway_engine.jobs import Jobs

ROOT = Path(__file__).resolve().parents[3]

@pytest.fixture(scope='session')
def database():
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        yield url

@pytest.fixture
def jobs(database):
    return Jobs(database, backend='thin-ledger')
