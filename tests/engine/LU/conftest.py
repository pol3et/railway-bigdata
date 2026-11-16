from tests.engine.TE.conftest import db, ctx  # noqa: F401

import pytest
import psycopg
from psycopg import sql
from uuid import uuid4


@pytest.fixture
def runtime_db(db):
    """Disposable role has runtime capabilities, never superuser privileges."""
    role='lookup_test_'+uuid4().hex
    db.execute(sql.SQL('CREATE ROLE {} NOLOGIN INHERIT').format(sql.Identifier(role)))
    capabilities=('rail_stats_reader','rail_catalog_reader','rail_record_reader','rail_document_reader',
                  'rail_result_reader','rail_result_writer','rail_step_runner','rail_agent_writer','rail_widget_writer')
    try:
        for member in capabilities:
            db.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(member),sql.Identifier(role)))
        with psycopg.connect(db.info.dsn,autocommit=True) as connection:
            connection.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(role)))
            assert connection.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0] is False
            yield connection
    finally:
        db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role)))
