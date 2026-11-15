"""Disposable database support; migrations use P's runner and C's manifest."""
from contextlib import contextmanager
from datetime import timezone
import json
import os
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from infra.containers.platform_ops import ROOT, migrate
from infra.containers.test_databases import (LIFECYCLE, advisory, database_record,
                                             maintenance_url, safe_drop)


@contextmanager
def migrated_test_database(owners, default_url):
    """Same signature/DSN contract, with durable age metadata and a maintenance lease."""
    base = os.environ.get('RAIL_TEST_DATABASE_URL', default_url)
    run_id = uuid4()
    name = 'rail_test_' + run_id.hex
    url = make_conninfo(base, dbname=name)
    with psycopg.connect(maintenance_url(base), autocommit=True) as admin:
        with advisory(admin, LIFECYCLE, shared=True, wait=True), advisory(admin, 'rail-env:db:' + name, wait=True):
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
            record = database_record(admin, name)
            try:
                now = admin.execute('SELECT clock_timestamp()').fetchone()[0]
                lane = os.environ.get('RAIL_TEST_LANE', os.environ.get('RAIL_LANE', 'unassigned'))
                import re
                if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', lane):
                    lane = 'unassigned'
                marker = {'schema': 'rail-test-db/1', 'run_id': str(run_id),
                          'created_at': now.astimezone(timezone.utc).isoformat(), 'lane': lane}
                admin.execute(sql.SQL('COMMENT ON DATABASE {} IS {}').format(sql.Identifier(name), sql.Literal(json.dumps(marker))))
                record = database_record(admin, name)
                with advisory(admin, 'rail-env:bootstrap', wait=True):
                    # Keep the previous lock key as well: older lane helpers still use it.
                    admin.execute('SELECT pg_advisory_lock(727018002)')
                    try:
                        migrate(ROOT, url, owners=owners)
                    finally:
                        admin.execute('SELECT pg_advisory_unlock(727018002)')
                yield url
            finally:
                result = safe_drop(admin, name, record)
                if result['action'] not in {'removed', 'absent'}:
                    print(json.dumps(result, sort_keys=True))
