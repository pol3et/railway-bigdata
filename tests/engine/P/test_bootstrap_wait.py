"""Bootstrap queueing must not inherit or leak maintenance-query deadlines."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
import time
from uuid import uuid4

import psycopg
import pytest

from infra.containers import test_support


def settings(connection):
    return tuple(connection.execute('SELECT current_setting(%s), current_setting(%s)',
        ('statement_timeout', 'lock_timeout')).fetchone())


def test_bootstrap_queue_wait_restores_query_deadlines(monkeypatch):
    key = 'release-fixture-regression:' + uuid4().hex
    original = test_support.advisory
    @contextmanager
    def isolated(connection, requested, **kwargs):
        assert requested == 'rail-env:bootstrap'
        with original(connection, key, **kwargs) as acquired:
            yield acquired
    monkeypatch.setattr(test_support, 'advisory', isolated)
    url = os.environ['RAIL_TEST_DATABASE_URL']
    with psycopg.connect(url, autocommit=True) as blocker, psycopg.connect(url, autocommit=True) as waiter:
        blocker.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))', (key,))
        waiter.execute("SET statement_timeout='100ms'")
        waiter.execute("SET lock_timeout='100ms'")
        def release():
            time.sleep(.3)
            blocker.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))', (key,))
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(release)
            with test_support.bootstrap_lease(waiter):
                assert settings(waiter) == ('100ms', '100ms')
                with pytest.raises(psycopg.errors.QueryCanceled):
                    waiter.execute('SELECT pg_sleep(.2)')
            future.result()
        assert settings(waiter) == ('100ms', '100ms')


def test_bootstrap_failure_restores_original_deadlines(monkeypatch):
    @contextmanager
    def unavailable(connection, key, **kwargs):
        assert settings(connection) == ('1min', '1min')
        raise RuntimeError('synthetic queue failure')
        yield
    monkeypatch.setattr(test_support, 'advisory', unavailable)
    with psycopg.connect(os.environ['RAIL_TEST_DATABASE_URL'], autocommit=True) as connection:
        connection.execute("SET statement_timeout='125ms'")
        connection.execute("SET lock_timeout='250ms'")
        with pytest.raises(RuntimeError, match='synthetic queue failure'):
            with test_support.bootstrap_lease(connection):
                pytest.fail('unavailable lease yielded')
        assert settings(connection) == ('125ms', '250ms')
