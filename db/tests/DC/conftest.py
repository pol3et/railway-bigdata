"""Real PostgreSQL tests; provider doubles require an explicit opt-in."""

from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest


ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
# Frozen PLAN.md migration prefix, in manifest order. C owns the production manifest.
PREFIX = (
    "0001_extensions.sql", "0002_roles.sql", "0003_schemas.sql",
    "0004_app.sql", "0005_ops.sql", "0006_raw_acq.sql", "0007_core_tables.sql",
    "0008_stats.sql", "0009_entities_facts.sql", "0010_documents.sql",
    "0011_catalogue.sql", "0012_review.sql", "0013_evaluation.sql",
)
OWNED = ("0014_conversation.sql", "0015_serving.sql", "0016_cross_keys.sql")


def pytest_addoption(parser):
    parser.addoption("--dc-standins", action="store_true", help="Use test-only DA/DB stand-ins")


@pytest.fixture(scope="session")
def migrated_database(request):
    database = "dc_test_" + uuid4().hex
    # Dedicated disposable Docker service. No credential files or ambient DSN.
    options = dict(host="127.0.0.1", port=55414, user="postgres", autocommit=True)
    with psycopg.connect(dbname="postgres", **options) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            with psycopg.connect(dbname=database, **options) as conn:
                if request.config.getoption("--dc-standins"):
                    conn.execute((HERE / "provider_standins.sql").read_text())
                else:
                    for filename in PREFIX:
                        path = ROOT / "db/migrations" / filename
                        assert path.is_file(), f"Missing real provider migration: {path}"
                        conn.execute(path.read_text())
                for filename in OWNED:
                    path = ROOT / "db/migrations" / filename
                    # Missing implementation is the intentional first RED result.
                    if path.is_file():
                        conn.execute(path.read_text())
            yield dict(options, dbname=database)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


@pytest.fixture
def db(migrated_database):
    with psycopg.connect(**dict(migrated_database, autocommit=False)) as conn:
        try:
            yield conn
        finally:
            conn.rollback()
