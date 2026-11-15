"""Disposable database support; migrations always use P's runner and C's manifest."""

from contextlib import contextmanager
import os
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from infra.containers.platform_ops import ROOT, migrate


@contextmanager
def migrated_test_database(owners, default_url):
    """Create/drop only our uniquely named database on the supplied test server."""
    base = os.environ.get("RAIL_TEST_DATABASE_URL", default_url)
    name = "rail_test_" + uuid4().hex
    url = make_conninfo(base, dbname=name)
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            # Roles are cluster-wide. The runner's lock in each isolated test
            # database cannot serialize CREATE/ALTER ROLE across databases.
            # Coordinate only setup on the shared base connection; release it
            # before yielding so independent test bodies still run concurrently.
            admin.execute("SELECT pg_advisory_lock(727018002)")
            try:
                migrate(ROOT, url, owners=owners)
            finally:
                admin.execute("SELECT pg_advisory_unlock(727018002)")
            yield url
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
