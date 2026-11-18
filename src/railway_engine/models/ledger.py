"""Postgres owns atomic money admission; session locks bound shared capacity."""
from contextlib import contextmanager
import hashlib
import time

import psycopg
from psycopg.types.json import Jsonb

from .settings import ModelUnavailable


def lock_key(text):
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], 'big', signed=True)


def remaining(deadline=None, cancel=None):
    if cancel is not None and cancel.is_set():
        raise TimeoutError('Model call cancelled')
    seconds = 45 if deadline is None else deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError('Model deadline expired')
    return seconds


class PostgresLedger:
    def __init__(self, connection, *, _worker=False):
        # A DSN is supplied by the host/environment, never read from a file.
        self.connection = connection
        self._worker = _worker

    def connect(self, *, deadline=None, cancel=None):
        from .bounded_io import connect
        remaining(deadline,cancel)
        return connect(self.connection, deadline if deadline is not None else time.monotonic()+45)

    def reserve(self, request, *, deadline=None, cancel=None):
        with self.connect(deadline=deadline, cancel=cancel) as db:
            return db.execute('SELECT ops.reserve_model_call(%s)', (Jsonb(request),)).fetchone()[0]

    def finish(self, attempt, result, *, deadline=None, cancel=None):
        deadline=time.monotonic()+45 if deadline is None else deadline
        if not self._worker:
            from .bounded_io import BoundedIO
            with BoundedIO('model',{'ledger':self.connection},deadline=deadline,cancel=cancel) as io:
                return io.call('finish',{'attempt':attempt,'result':result})
        with self.connect(deadline=deadline,cancel=cancel) as db:
            return db.execute('SELECT ops.record_model_call(%s,%s)', (attempt, Jsonb(result))).fetchone()[0]

    def stage(self, attempt, result, expires_at, *, deadline=None, cancel=None):
        with self.connect(deadline=deadline,cancel=cancel) as db:
            return db.execute('SELECT ops.stage_model_completion(%s,%s,%s)',
                              (attempt,Jsonb(result),expires_at)).fetchone()[0]

    def account(self, attempt, result, *, deadline=None, cancel=None):
        """Metadata-only receipt after generation stopped; never publish an answer."""
        with self.connect(deadline=deadline,cancel=cancel) as db:
            return db.execute('SELECT ops.record_model_accounting_receipt(%s,%s)',
                              (attempt,Jsonb(result))).fetchone()[0]

    def room_left(self, workspace, role, profile):
        with self.connect() as db:
            return db.execute('SELECT ops.model_room_left(%s,%s,%s)', (workspace, role, profile)).fetchone()[0]

    @contextmanager
    def request_lock(self, identity, *, deadline=None, cancel=None):
        with self.connect(deadline=deadline, cancel=cancel) as db:
            # Same paid step has one in-flight sender. Process loss releases this
            # lock, but leaves its reservation and start envelope intact.
            while not db.execute('SELECT pg_try_advisory_lock(%s)', (lock_key('model-request:'+identity),)).fetchone()[0]:
                time.sleep(min(.025, remaining(deadline, cancel)))
            remaining(deadline, cancel)
            try:
                yield
            finally:
                db.execute('SELECT pg_advisory_unlock(%s)', (lock_key('model-request:'+identity),))

    @contextmanager
    def capacity(self, profile, role, interactive_window=True, *, deadline=None, cancel=None):
        maximum = profile.capabilities.get('concurrency') or 1
        if type(maximum) is not int or not 1 <= maximum <= 64:
            raise ModelUnavailable('Invalid qualified provider capacity')
        first = 1 if role['priority'] == 'batch' and interactive_window else 0
        with self.connect(deadline=deadline, cancel=cancel) as db:
            acquired = []
            try:
                for namespace, slots in (
                    (f'model-queue:{profile.name}:{role["queue"]}', range(role['concurrency'])),
                    (f'model-provider:{profile.name}', range(first, maximum)),
                ):
                    for slot in slots:
                        key = lock_key(f'{namespace}:{slot}')
                        if db.execute('SELECT pg_try_advisory_lock(%s)', (key,)).fetchone()[0]:
                            acquired.append(key)
                            break
                    else:
                        raise ModelUnavailable('Provider or queue capacity unavailable')
                yield
            finally:
                for key in reversed(acquired):
                    db.execute('SELECT pg_advisory_unlock(%s)', (key,))
