"""Run real PostgreSQL DDL; DA stand-in is allowed only before provider merge."""
import os
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = ROOT / 'db/migrations'
DB_FILES = ['0008_stats.sql', '0009_entities_facts.sql', '0010_documents.sql',
            '0011_catalogue.sql', '0012_review.sql', '0013_evaluation.sql']
DA_FILES = ['0001_extensions.sql', '0002_roles.sql', '0003_schemas.sql',
            '0004_app.sql', '0005_ops.sql', '0006_raw_acq.sql', '0007_core_tables.sql']
DSN = 'host=127.0.0.1 port=55413 dbname=railway_db_test user=postgres'


@pytest.fixture(scope='session')
def database():
    missing = [name for name in DB_FILES if not (MIGRATIONS / name).exists()]
    assert not missing, f'Missing DB implementation migrations: {missing}'
    conn = psycopg.connect(DSN, autocommit=True)
    # The service is disposable; never point this harness at a non-test database.
    assert conn.info.dbname == 'railway_db_test' and conn.info.port == 55413
    foundation = sorted(MIGRATIONS.glob('000[1-7]_*.sql'))
    if foundation:
        assert len(foundation) == 7, 'Incomplete DA prefix'
        for path in foundation:
            conn.execute(path.read_text())
    else:
        assert os.getenv('DB_REQUIRE_DA') != '1', 'Real DA migrations required'
        conn.execute((Path(__file__).parent / 'foundation_standin.sql').read_text())
    for name in DB_FILES:
        conn.execute((MIGRATIONS / name).read_text())
    yield conn
    conn.close()


@pytest.fixture
def db(database):
    with database.transaction(force_rollback=True):
        yield database
