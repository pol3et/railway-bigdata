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

@pytest.fixture
def identity(jobs):
    from uuid import uuid4
    from railway_engine.jobs import JobContext
    workspace, actor = uuid4(), uuid4()
    with jobs.connection() as db:
        db.execute("INSERT INTO app.workspace(id,slug,name,kind) VALUES (%s,%s,'JS synthetic','test')", (workspace, 'js_' + workspace.hex))
        db.execute("INSERT INTO app.user_account(id,display_name,platform_role,status) VALUES (%s,'JS actor','admin','active')", (actor,))
    return JobContext(workspace, uuid4(), actor)

@pytest.fixture
def login(jobs):
    from uuid import uuid4
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    names = []
    def create(group):
        name = 'js_' + uuid4().hex
        with jobs.connection() as db:
            db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT').format(sql.Identifier(name)))
            names.append(name)
            db.execute(sql.SQL('GRANT {} TO {} WITH INHERIT TRUE').format(sql.Identifier(group), sql.Identifier(name)))
            db.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}').format(sql.Identifier(db.info.dbname), sql.Identifier(name)))
        return make_conninfo(jobs.dsn, user=name)
    yield create
    with jobs.connection() as db:
        for name in names:
            db.execute(sql.SQL('DROP OWNED BY {}').format(sql.Identifier(name)))
            db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(name)))
