"""Run the merged DA/DB manifest prefix against disposable PostgreSQL."""
import json
from hashlib import sha256
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = ROOT / 'db/migrations'
DB_FILES = ['0008_stats.sql', '0009_entities_facts.sql', '0010_documents.sql',
            '0011_catalogue.sql', '0012_review.sql', '0013_evaluation.sql']
DSN = 'host=127.0.0.1 port=55413 dbname=railway_db_test user=postgres'


@pytest.fixture(scope='session')
def database():
    missing = [name for name in DB_FILES if not (MIGRATIONS / name).exists()]
    assert not missing, f'Missing DB implementation migrations: {missing}'
    conn = psycopg.connect(DSN, autocommit=True)
    # The service is disposable; never point this harness at a non-test database.
    assert conn.info.dbname == 'railway_db_test' and conn.info.port == 55413
    conn.execute('CREATE TABLE IF NOT EXISTS public.db_lane_migration (name text PRIMARY KEY, digest text NOT NULL)')
    manifest = json.loads((Path(__file__).parent / 'manifest-prefix.json').read_text())
    for name in manifest['migrations']:
        path = MIGRATIONS / name
        assert path.is_file(), f'Real provider migration required: {path.name}'
        source = path.read_text()
        digest = sha256(source.encode()).hexdigest()
        previous = conn.execute('SELECT digest FROM public.db_lane_migration WHERE name=%s', (path.name,)).fetchone()
        if previous:
            assert previous == (digest,), f'Migration changed: recreate the disposable test volume: {path.name}'
            continue
        with conn.transaction():
            conn.execute(source)
            conn.execute('INSERT INTO public.db_lane_migration VALUES (%s,%s)', (path.name,digest))
    yield conn
    conn.close()


@pytest.fixture
def db(database):
    with database.transaction(force_rollback=True):
        yield database
