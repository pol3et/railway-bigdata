"""Disposable PostgreSQL; explicit frozen migration order, no ambient credentials."""
from pathlib import Path
from uuid import uuid4
import psycopg
from psycopg import sql
import pytest

ROOT = Path(__file__).resolve().parents[3]
from infra.containers.test_support import migrated_test_database
from psycopg.conninfo import conninfo_to_dict

OWNERS = {"DA", "DB", "DC", "T", "S", "G", "R", "J"}

@pytest.fixture(scope='session')
def migrated_database():
    with migrated_test_database(OWNERS | {"TC","EI","EP"}, 'postgresql://postgres@127.0.0.1:55421/postgres') as url:
        options = dict(conninfo_to_dict(url), autocommit=True)
        yield options

@pytest.fixture
def db(migrated_database):
    with psycopg.connect(**dict(migrated_database, autocommit=False)) as conn:
        yield conn
        conn.rollback()
