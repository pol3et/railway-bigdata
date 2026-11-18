"""Disposable database support; migrations use P's runner and C's manifest."""
from contextlib import contextmanager
from datetime import timezone
import json
import os
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from infra.containers.platform_ops import ROOT, migrate
from infra.containers.test_databases import (LIFECYCLE, advisory, database_record,
                                             maintenance_url, safe_drop)


def migrate_test_prefix(url, through):
    """Apply a contiguous manifest prefix for tests of a historical schema boundary."""
    manifest = json.loads((ROOT / "contracts/migrations.json").read_text())
    entries = manifest["migrations"]
    end = next(i for i, entry in enumerate(entries) if entry["file"] == through)
    manifest["migrations"] = entries[:end + 1]
    scratch = Path.home() / ".cache/agents/pytest"
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="migration-prefix-", dir=scratch) as directory:
        root = Path(directory)
        (root / "contracts").mkdir()
        (root / "db/migrations").mkdir(parents=True)
        (root / "contracts/migrations.json").write_text(json.dumps(manifest))
        for entry in manifest["migrations"]:
            shutil.copyfile(ROOT / "db/migrations" / entry["file"],
                            root / "db/migrations" / entry["file"])
        migrate(root, url)


@contextmanager
def bootstrap_lease(admin):
    """Queue for shared fixture migrations without relaxing query/cleanup limits."""
    previous = admin.execute("SELECT current_setting('statement_timeout'), current_setting('lock_timeout')").fetchone()
    def restore():
        if not admin.closed:
            admin.execute("SELECT set_config('statement_timeout',%s,false), set_config('lock_timeout',%s,false)", previous)
    try:
        admin.execute("SET statement_timeout = '60s'")
        admin.execute("SET lock_timeout = '60s'")
        with advisory(admin, 'rail-env:bootstrap', wait=True):
            # Retain compatibility with older lanes using the original lock key.
            admin.execute('SELECT pg_advisory_lock(727018002)')
            try:
                restore()
                yield
            finally:
                if not admin.closed:
                    admin.execute('SELECT pg_advisory_unlock(727018002)')
    finally:
        restore()


@contextmanager
def migrated_test_database(owners, default_url, *, through=None):
    """Apply the full manifest (or an explicit prefix) under a maintenance lease.

    ``owners`` remains a compatibility argument for older fixtures; filtering by
    owner is unsafe now that migrations append across component boundaries.
    """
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
                with bootstrap_lease(admin):
                    if through is None:
                        migrate(ROOT, url)
                    else:
                        migrate_test_prefix(url, through)
                yield url
            finally:
                # Client close can precede the backend disappearing from
                # pg_stat_activity. Wait briefly for it; never force a session off.
                deadline = time.monotonic() + 5
                while True:
                    result = safe_drop(admin, name, record)
                    if result.get('reason') != 'database has active connections' or time.monotonic() >= deadline:
                        break
                    time.sleep(.05)
                if result['action'] not in {'removed', 'absent'}:
                    print(json.dumps(result, sort_keys=True))
