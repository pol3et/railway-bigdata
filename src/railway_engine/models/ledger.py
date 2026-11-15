"""Postgres owns atomic money admission; session locks bound shared capacity."""
from contextlib import contextmanager
import hashlib

import psycopg
from psycopg.types.json import Jsonb

from .settings import ModelUnavailable


def lock_key(text):
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], 'big', signed=True)


class PostgresLedger:
    def __init__(self, connection):
        # A DSN is supplied by the host/environment, never read from a file.
        self.connection = connection

    def connect(self):
        if isinstance(self.connection, dict):
            return psycopg.connect(**dict(self.connection, autocommit=True))
        return psycopg.connect(self.connection, autocommit=True)

    def reserve(self, request):
        with self.connect() as db:
            return db.execute('SELECT ops.reserve_model_call(%s)', (Jsonb(request),)).fetchone()[0]

    def finish(self, attempt, result):
        with self.connect() as db:
            return db.execute('SELECT ops.record_model_call(%s,%s)', (attempt, Jsonb(result))).fetchone()[0]

    def room_left(self, workspace, role, profile):
        with self.connect() as db:
            return db.execute('SELECT ops.model_room_left(%s,%s,%s)', (workspace, role, profile)).fetchone()[0]

    @contextmanager
    def request_lock(self, identity):
        with self.connect() as db:
            # Same paid step has one in-flight sender. Process loss releases this
            # lock, but leaves its reservation and start envelope intact.
            db.execute('SELECT pg_advisory_lock(%s)', (lock_key('model-request:'+identity),))
            try:
                yield
            finally:
                db.execute('SELECT pg_advisory_unlock(%s)', (lock_key('model-request:'+identity),))

    @contextmanager
    def capacity(self, profile, role, interactive_window=True):
        maximum = profile.capabilities.get('concurrency') or 1
        if type(maximum) is not int or not 1 <= maximum <= 64:
            raise ModelUnavailable('Invalid qualified provider capacity')
        first = 1 if role['priority'] == 'batch' and interactive_window else 0
        with self.connect() as db:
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
