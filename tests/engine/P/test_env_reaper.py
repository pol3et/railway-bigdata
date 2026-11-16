"""Real PostgreSQL lease/age tests use isolated databases on the shared test server."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import importlib
import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from infra.containers import test_support
ROOT = Path(__file__).resolve().parents[3]


def databases():
    assert (ROOT / 'infra/containers/test_databases.py').is_file(), 'test database reaper missing'
    return importlib.import_module('infra.containers.test_databases')


@pytest.fixture
def admin():
    base = os.environ['RAIL_TEST_DATABASE_URL']
    with psycopg.connect(make_conninfo(base, dbname='postgres'), autocommit=True) as conn:
        yield conn


def marker(name, *, hours=3):
    return {'schema': 'rail-test-db/1', 'run_id': str(__import__('uuid').UUID(name[10:])),
            'created_at': (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(), 'lane': 'b-env'}


@contextmanager
def fixture_db(admin, value='old'):
    name = 'rail_test_' + uuid4().hex
    admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    try:
        if value == 'old':
            value = marker(name)
        if value is not None:
            comment = json.dumps(value) if isinstance(value, dict) else value
            admin.execute(sql.SQL('COMMENT ON DATABASE {} IS {}').format(sql.Identifier(name), sql.Literal(comment)))
        yield name
    finally:
        admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))


def exists(admin, name):
    return admin.execute('SELECT EXISTS(SELECT 1 FROM pg_database WHERE datname=%s)', (name,)).fetchone()[0]


def test_old_marked_database_dry_run_then_drop_and_repeat(admin):
    mod = databases()
    with fixture_db(admin) as name:
        assert mod.reap_one(admin, name, older_than_hours=1, dry_run=True)['action'] == 'would_remove'
        assert exists(admin, name)
        assert mod.reap_one(admin, name, older_than_hours=1, dry_run=False)['action'] == 'removed'
        assert not exists(admin, name)
        assert mod.reap_one(admin, name, older_than_hours=1, dry_run=False)['action'] == 'absent'


@pytest.mark.parametrize('case', ['unmarked', 'malformed', 'future', 'young', 'oversized', 'version', 'uuid', 'timestamp', 'uuid_type'])
def test_unprovable_or_recent_age_is_retained(admin, case):
    mod = databases()
    with fixture_db(admin, None) as name:
        value = marker(name)
        if case == 'unmarked':
            value = None
        elif case == 'malformed':
            value = '{broken'
        elif case == 'oversized':
            value = 'x'*4097
        elif case == 'future':
            value = marker(name, hours=-1)
        elif case == 'young':
            value = marker(name, hours=.1)
        elif case == 'version':
            value['schema'] = 'rail-test-db/99'
        elif case == 'uuid_type':
            value['run_id'] = 42
        elif case == 'uuid':
            value['run_id'] = str(uuid4())
        else:
            value['created_at'] = 'yesterday'
        comment = json.dumps(value) if isinstance(value, dict) else value
        admin.execute(sql.SQL('COMMENT ON DATABASE {} IS {}').format(sql.Identifier(name), sql.Literal(comment)))
        row = mod.reap_one(admin, name, older_than_hours=1, dry_run=False)
        assert row['action'] == 'kept'
        assert exists(admin, name)


def test_connected_old_database_survives_and_connection_remains_usable(admin):
    mod = databases()
    with fixture_db(admin) as name:
        with psycopg.connect(make_conninfo(os.environ['RAIL_TEST_DATABASE_URL'], dbname=name)) as connection:
            assert mod.reap_one(admin, name, older_than_hours=1, dry_run=False)['action'] == 'refused'
            assert connection.execute('SELECT 42').fetchone()[0] == 42
        assert mod.reap_one(admin, name, older_than_hours=1, dry_run=False)['action'] == 'removed'


def test_maintenance_lease_protects_database_without_a_target_connection(admin):
    mod = databases()
    with fixture_db(admin) as name:
        with psycopg.connect(os.environ['RAIL_TEST_DATABASE_URL'], autocommit=True) as lease:
            lease.execute("SELECT pg_advisory_lock(hashtextextended('rail-env:db:' || %s, 0))", (name,))
            assert mod.reap_one(admin, name, older_than_hours=1, dry_run=False)['action'] == 'refused'
        assert mod.reap_one(admin, name, older_than_hours=1, dry_run=False)['action'] == 'removed'


def test_helper_marks_and_holds_lease_until_safe_cleanup(admin, monkeypatch):
    mod = databases()
    migrations = []
    monkeypatch.setattr(test_support, 'migrate', lambda *a, **kw: migrations.append(kw))
    with test_support.migrated_test_database({'DA'}, os.environ['RAIL_TEST_DATABASE_URL']) as url:
        assert migrations == [{}]  # Full manifest, never an owner-filtered subset.
        from psycopg.conninfo import conninfo_to_dict
        name = conninfo_to_dict(url)['dbname']
        comment = admin.execute("SELECT shobj_description(oid,'pg_database') FROM pg_database WHERE datname=%s", (name,)).fetchone()[0]
        assert json.loads(comment)['schema'] == 'rail-test-db/1'
        # Make it old without affecting the helper's lease.
        admin.execute(sql.SQL('COMMENT ON DATABASE {} IS {}').format(sql.Identifier(name), sql.Literal(json.dumps(marker(name)))))
        assert mod.reap_one(admin, name, older_than_hours=1, dry_run=False)['action'] == 'refused'
    # Metadata changed: helper must retain it instead of deleting a changed identity.
    assert exists(admin, name)
    assert mod.reap_one(admin, name, older_than_hours=1, dry_run=False)['action'] == 'removed'


def test_migration_failure_drops_only_its_database(admin, monkeypatch):
    databases()
    created = []
    def fail(root, url, **kwargs):
        from psycopg.conninfo import conninfo_to_dict
        created.append(conninfo_to_dict(url)['dbname'])
        raise RuntimeError('synthetic migration failure')
    monkeypatch.setattr(test_support, 'migrate', fail)
    with pytest.raises(RuntimeError, match='synthetic migration'):
        with test_support.migrated_test_database({'DA'}, os.environ['RAIL_TEST_DATABASE_URL']):
            pytest.fail('must not yield')
    assert len(created) == 1
    assert not exists(admin, created[0])


def test_wrong_database_role_refuses_before_mutation(admin):
    mod = databases()
    with fixture_db(admin) as name:
        admin.execute('SET ROLE rail_catalog_reader')
        try:
            with pytest.raises(ValueError, match='postgres'):
                mod.reap_one(admin, name, older_than_hours=1, dry_run=False)
        finally:
            admin.execute('RESET ROLE')
        assert exists(admin, name)


@pytest.mark.parametrize('hours', [0, -1, float('nan'), float('inf')])
def test_invalid_age_refuses_before_docker(hours):
    with pytest.raises(ValueError):
        databases().reap(older_than_hours=hours, dry_run=True, database=None)


def test_two_reapers_remove_once(admin):
    mod = databases()
    with fixture_db(admin) as name:
        def reap():
            with psycopg.connect(os.environ['RAIL_TEST_DATABASE_URL'], autocommit=True) as connection:
                return mod.reap_one(connection, name, older_than_hours=1, dry_run=False)
        with ThreadPoolExecutor(2) as pool:
            rows = list(pool.map(lambda _: reap(), range(2)))
        assert sum(r['action'] == 'removed' for r in rows) == 1
        assert not exists(admin, name)


def test_identity_change_between_inventory_and_lease_retains_database(admin, monkeypatch):
    mod = databases()
    with fixture_db(admin) as name:
        original = mod.database_record
        calls = 0
        def changed(connection, database):
            nonlocal calls
            row = original(connection, database)
            calls += 1
            if calls == 2 and row:
                row['oid'] += 1
            return row
        monkeypatch.setattr(mod, 'database_record', changed)
        assert mod.reap_one(admin, name, older_than_hours=1, dry_run=False)['action'] == 'refused'
        assert exists(admin, name)


def test_foreign_endpoint_refuses(monkeypatch):
    mod = databases()
    monkeypatch.setenv('RAIL_TEST_DATABASE_URL', 'postgresql://postgres@127.0.0.1:55458/postgres')
    with pytest.raises(ValueError, match='shared'):
        mod.reap(older_than_hours=1, dry_run=True, database=None)


def test_helper_records_server_time_in_utc(admin, monkeypatch):
    from psycopg.conninfo import conninfo_to_dict
    connect = psycopg.connect
    def local_timezone(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.execute("SET TIME ZONE 'Asia/Yerevan'")
        return connection
    monkeypatch.setattr(test_support.psycopg, 'connect', local_timezone)
    monkeypatch.setattr(test_support, 'migrate', lambda *a, **kw: None)
    with test_support.migrated_test_database({'DA'}, os.environ['RAIL_TEST_DATABASE_URL']) as url:
        name = conninfo_to_dict(url)['dbname']
        raw = admin.execute("SELECT shobj_description(oid,'pg_database') FROM pg_database WHERE datname=%s", (name,)).fetchone()[0]
        created = json.loads(raw)['created_at']
        assert created.endswith('+00:00')
    assert not exists(admin, name)
