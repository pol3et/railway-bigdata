"""TC tests use the real migrated database; all records are synthetic."""
import importlib.util
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict
from infra.containers.test_support import migrated_test_database

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('tc_time_fixture', ROOT / 'db/tests/T/conftest.py')
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
class Factory(fixtures.Factory):
    def bind_inputs(self):
        if self.input_store is not None and self.input_store.db is not self.db:
            from railway_engine.storage import Storage

            self.input_store = Storage(
                self.input_store.root, self.db, mount_marker=self.input_store.marker
            )

    def capture(self, *args, **kwargs):
        self.bind_inputs()
        return super().capture(*args, **kwargs)

    def publish(self, *args, **kwargs):
        self.bind_inputs()
        return super().publish(*args, **kwargs)

@pytest.fixture(scope='session')
def database():
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        yield dict(conninfo_to_dict(url), autocommit=True)

@pytest.fixture
def db(database):
    with psycopg.connect(**dict(database, autocommit=False)) as conn:
        yield conn
        conn.rollback()

@pytest.fixture
def f(db):
    return Factory(db)

@pytest.fixture
def committed_database(database):
    from psycopg import sql
    from uuid import uuid4
    name='rail_test_tc_'+uuid4().hex
    with psycopg.connect(**dict(database,dbname='postgres')) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {} TEMPLATE {}').format(sql.Identifier(name),sql.Identifier(database['dbname'])))
        try:
            yield dict(database,dbname=name)
        finally:
            admin.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))
