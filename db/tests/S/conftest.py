"""Disposable PostgreSQL; explicit frozen migration order, no ambient credentials."""
from pathlib import Path
from uuid import uuid4
import psycopg
from psycopg import sql
import pytest

ROOT = Path(__file__).resolve().parents[3]
PREFIX = (
    '0001_extensions.sql', '0002_roles.sql', '0003_schemas.sql', '0004_app.sql',
    '0005_ops.sql', '0006_raw_acq.sql', '0007_core_tables.sql', '0008_stats.sql',
    '0009_entities_facts.sql', '0010_documents.sql', '0011_catalogue.sql',
    '0012_review.sql', '0013_evaluation.sql', '0014_conversation.sql',
    '0015_serving.sql', '0016_cross_keys.sql',
)
OWNED = ('0017b_read_views.sql', '0018b_app_writes.sql', '0019_grants.sql')


def pytest_addoption(parser):
    parser.addoption('--s-time-standin', action='store_true', default=False)


@pytest.fixture(scope='session')
def migrated_database(request):
    options = dict(host='127.0.0.1', port=55421, user='postgres', autocommit=True)
    name = 's_test_' + uuid4().hex
    with psycopg.connect(dbname='postgres', **options) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        try:
            with psycopg.connect(dbname=name, **options) as conn:
                for filename in PREFIX:
                    conn.execute((ROOT / 'db/migrations' / filename).read_text())
                if request.config.getoption('--s-time-standin'):
                    conn.execute((Path(__file__).parent / 'time_standin.sql').read_text())
                else:
                    conn.execute((ROOT / 'db/migrations/0017a_time.sql').read_text())
                for filename in OWNED:
                    path = ROOT / 'db/migrations' / filename
                    assert path.exists(), f'Missing S migration: {filename}'
                    conn.execute(path.read_text())
                    if filename == '0017b_read_views.sql' and not request.config.getoption('--s-time-standin'):
                        conn.execute((ROOT / 'db/migrations/0018a_canonical_writes.sql').read_text())
            yield dict(options, dbname=name)
        finally:
            admin.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))


@pytest.fixture
def db(migrated_database):
    with psycopg.connect(**dict(migrated_database, autocommit=False)) as conn:
        yield conn
        conn.rollback()
