"""Leased disposable databases and an age/ownership checked, non-forcing reaper."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
import os
import re
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from infra.containers.environment import (Refused, compose, labels, project_containers,
                                           run, shared_container, shared_environment, shared_target)

NAME = re.compile(r'rail_test_[0-9a-f]{32}')
LIFECYCLE = 'rail-env:lifecycle'


def bounded(connection):
    connection.execute("SET statement_timeout = '5s'")
    connection.execute("SET lock_timeout = '5s'")


def maintenance_url(base):
    return make_conninfo(base, dbname='postgres', connect_timeout=5,
                         options='-c statement_timeout=5000 -c lock_timeout=5000')


def authority(connection):
    user, session, database = connection.execute('SELECT current_user, session_user, current_database()').fetchone()
    if (user, session, database) != ('postgres', 'postgres', 'postgres'):
        raise Refused('reaper requires the postgres role on the postgres maintenance database')
    bounded(connection)


@contextmanager
def advisory(connection, key, *, shared=False, wait=False):
    suffix = '_shared' if shared else ''
    function = 'pg_advisory_lock' + suffix if wait else 'pg_try_advisory_lock' + suffix
    value = connection.execute(f'SELECT {function}(hashtextextended(%s,0))', (key,)).fetchone()[0]
    acquired = wait or value
    try:
        yield bool(acquired)
    finally:
        if acquired and not connection.closed:
            connection.execute(f'SELECT pg_advisory_unlock{suffix}(hashtextextended(%s,0))', (key,))


def database_record(connection, name):
    row = connection.execute("""SELECT oid, pg_get_userbyid(datdba),
        CASE WHEN octet_length(shobj_description(oid,'pg_database')) <= 4096
             THEN shobj_description(oid,'pg_database') ELSE NULL END,
        clock_timestamp(), datistemplate
        FROM pg_database WHERE datname=%s""", (name,)).fetchone()
    return dict(zip(('oid', 'owner', 'marker', 'now', 'template'), row)) if row else None


def identity(record):
    return {k: v for k, v in record.items() if k != 'now'} if record else None


def age_reason(name, record, older_than_hours):
    if not NAME.fullmatch(name) or record['template'] or record['owner'] != 'postgres':
        return 'unproven test database ownership'
    try:
        value = json.loads(record['marker'])
        if not isinstance(value, dict) or value.get('schema') != 'rail-test-db/1':
            return 'unsupported or missing marker'
        if not isinstance(value.get('run_id'), str) or UUID(value['run_id']).hex != name[10:]:
            return 'run identity does not match'
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', value['lane']):
            return 'invalid lane marker'
        created = datetime.fromisoformat(value['created_at'])
        if created.tzinfo is None:
            return 'timestamp has no timezone'
        age = (record['now'] - created).total_seconds()
        if age < 0:
            return 'creation time is in the future'
        if age < older_than_hours * 3600:
            return 'database is younger than threshold'
    except (TypeError, ValueError, KeyError, OverflowError):
        return 'missing or malformed marker'
    return None


def validate_age(hours):
    if not math.isfinite(hours) or hours <= 0:
        raise Refused('age must be finite and positive')


def active(connection, name):
    return connection.execute('SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE datname=%s)', (name,)).fetchone()[0]


def safe_drop(connection, name, record):
    """The caller holds the lease. Revalidate and let PostgreSQL guard connection races."""
    current = database_record(connection, name)
    row = {'resource': name, 'action': 'absent', 'reason': 'database already absent'}
    if current is None:
        return row
    if identity(current) != identity(record):
        return {**row, 'action': 'refused', 'reason': 'database identity changed'}
    if active(connection, name):
        return {**row, 'action': 'refused', 'reason': 'database has active connections'}
    try:
        connection.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))
    except (psycopg.errors.ObjectInUse, psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled):
        return {**row, 'action': 'refused', 'reason': 'database became busy or drop timed out'}
    except psycopg.Error:
        return {**row, 'action': 'failed', 'reason': 'database drop failed'}
    return {**row, 'action': 'removed', 'reason': 'unleased test database removed'}


def reap_one(connection, name, *, older_than_hours, dry_run):
    validate_age(older_than_hours)
    authority(connection)
    row = {'resource': name, 'action': 'kept', 'reason': 'unproven test database name'}
    if not NAME.fullmatch(name):
        return row
    record = database_record(connection, name)
    if record is None:
        return {**row, 'action': 'absent', 'reason': 'database already absent'}
    reason = age_reason(name, record, older_than_hours)
    if reason:
        return {**row, 'reason': reason}
    with advisory(connection, 'rail-env:db:' + name) as acquired:
        if not acquired:
            return {**row, 'action': 'refused', 'reason': 'test run holds database lease'}
        current = database_record(connection, name)
        if current is None:
            return {**row, 'action': 'absent', 'reason': 'database already absent'}
        if identity(record) != identity(current):
            return {**row, 'action': 'refused', 'reason': 'database identity changed'}
        if active(connection, name):
            return {**row, 'action': 'refused', 'reason': 'database has active connections'}
        if dry_run:
            return {**row, 'action': 'would_remove', 'reason': 'old marked database without active lease or connection'}
        return safe_drop(connection, name, record)


def shared_url():
    project, port = shared_target()
    base = os.environ.get('RAIL_TEST_DATABASE_URL', f'postgresql://postgres@127.0.0.1:{port}/postgres')
    parts = conninfo_to_dict(base)
    if (parts.get('host'), parts.get('port'), parts.get('user'), parts.get('dbname')) != (
            '127.0.0.1', str(port), 'postgres', 'postgres') or parts.get('hostaddr') not in {None, '127.0.0.1'}:
        raise Refused('reaper connection does not identify the shared postgres server')
    shared_container(project, port, allow_legacy=True)
    return maintenance_url(base)


def reap(*, older_than_hours: float, dry_run: bool, database: str | None) -> list[dict]:
    validate_age(older_than_hours)
    if database is not None and not NAME.fullmatch(database):
        raise Refused('database must be a full disposable test name')
    with psycopg.connect(shared_url(), autocommit=True) as connection:
        authority(connection)
        with advisory(connection, LIFECYCLE, shared=True, wait=True):
            names = [database] if database else [r[0] for r in connection.execute(
                "SELECT datname FROM pg_database WHERE datname LIKE 'rail\\_test\\_%' ORDER BY datname").fetchall()]
            return [reap_one(connection, name, older_than_hours=older_than_hours, dry_run=dry_run) for name in names]


def stop_shared(project, port):
    current = project_containers(project)
    if not current:
        return [{'resource': project, 'action': 'absent', 'reason': 'no containers'}]
    if any(any((c['labels'] or {}).get(k) != v for k, v in labels('shared').items()) for c in current):
        raise Refused('legacy or foreign shared instance requires orchestrator cutover')
    if all(c['status'] == 'exited' for c in current):
        return [{'resource': project, 'action': 'kept', 'reason': 'already stopped; volumes preserved'}]
    shared_container(project, port)
    url = f'postgresql://postgres@127.0.0.1:{port}/postgres'
    connection = psycopg.connect(maintenance_url(url), autocommit=True)
    try:
        authority(connection)
        acquired = connection.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,0))', (LIFECYCLE,)).fetchone()[0]
        if not acquired or connection.execute("""SELECT EXISTS(SELECT 1 FROM pg_stat_activity
            WHERE backend_type='client backend' AND pid <> pg_backend_pid())""").fetchone()[0]:
            raise Refused('shared stop refused while test clients or leases are active')
        # Keep the exclusive lock until the database is stopped; close releases it on failure.
        run([*compose(project, 'shared'), 'stop', '--timeout', '10', 'database'],
            env=shared_environment(project, port), timeout=30)
    finally:
        connection.close()
    return [{'resource': project, 'action': 'kept', 'reason': 'stopped; volumes preserved'}]
