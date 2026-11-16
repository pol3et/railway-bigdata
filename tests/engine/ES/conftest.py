"""One migrated database, isolated conversations, immutable synthetic revisions."""
import psycopg
import pytest
from infra.containers.test_support import migrated_test_database
from tests.engine.BE.live_fixture import publish_catalogue, saved_widget

@pytest.fixture(scope='session')
def es_database(tmp_path_factory):
    root=tmp_path_factory.mktemp('es-database')
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        with psycopg.connect(url, autocommit=True) as connection:
            publish_catalogue(connection, root)
            yield connection, root

@pytest.fixture
def db(es_database,tmp_path,monkeypatch):
    from tests.engine.ES.fixtures import publish_synthetic
    connection,root=es_database
    publish_synthetic(connection,root/'synthetic')
    monkeypatch.setenv('RAIL_WORKSPACE_DATABASE_URL', connection.info.dsn)
    yield connection

@pytest.fixture
def selected(db):
    return saved_widget(db)
