"""DA SQL contracts through C's manifest and P's real migration runner."""

import os
import subprocess
import uuid
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
import pytest

from infra.containers.test_support import migrate_test_prefix
from infra.containers.environment import shared_container

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
COMPOSE = ["docker", "compose", "--env-file", os.devnull, "-p",
           os.environ.get("COMPOSE_PROJECT_NAME", "eng-int"), "-f",
           str(ROOT / "infra/containers/compose.test.yaml")]
BASE_URL = os.environ.get("RAIL_TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:55430/postgres")


def command(*args, input=None):
    parts = conninfo_to_dict(BASE_URL)
    if parts.get('host') == '127.0.0.1' and parts.get('port') in {'55430', '55461'}:
        port = int(parts['port'])
        project = 'rail-shared' if port == 55430 else 'rail-shared-benv'
        container = shared_container(project, port, allow_legacy=True)
        prefix = ['docker', 'exec', '-i', container['id']]
    else:
        prefix = [*COMPOSE, 'exec', '-T', 'db']
    result = subprocess.run(
        [*prefix, *args],
        input=input, text=True, capture_output=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


def sql(database, statement):
    with psycopg.connect(make_conninfo(BASE_URL, dbname=database), autocommit=True) as conn:
        cur = conn.execute(statement)
        return "\n".join("|".join(str(value) for value in row) for row in cur.fetchall()) if cur.description else ""


def apply_prefix(database, through="0007_core_tables.sql"):
    migrate_test_prefix(make_conninfo(BASE_URL, dbname=database), through)


@pytest.fixture
def empty_database():
    name = "da_test_" + uuid.uuid4().hex
    sql("postgres", f"CREATE DATABASE {name}")
    try:
        yield name
    finally:
        sql("postgres", f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def database(empty_database):
    apply_prefix(empty_database)
    return empty_database


def contract(database, name):
    sql(database, "BEGIN;\n" + (HERE / "helpers.sql").read_text()
        + (HERE / f"{name}.sql").read_text() + "\nROLLBACK;")


def snapshot(database):
    dump = command("pg_dump", "-U", "postgres", "-d", database,
                   "--schema-only", "--no-security-labels")
    # pg_dump randomizes only these client-side guard tokens on each call.
    schema = "\n".join(line for line in dump.splitlines()
                       if not line.startswith(("\\restrict ", "\\unrestrict ")))
    tables = sql(database, """
        SELECT format('%I.%I', schemaname, tablename) FROM pg_tables
        WHERE schemaname NOT IN ('pg_catalog','information_schema') ORDER BY 1
    """).splitlines()
    data = [sql(database, f"SELECT coalesce(jsonb_agg(r ORDER BY r::text),'[]') "
                f"FROM (SELECT to_jsonb(t) r FROM {table} t) rows") for table in tables]
    return schema, data


def test_empty_database_migrates(empty_database):
    apply_prefix(empty_database)
    contract(empty_database, "test_empty_database_migrates")
    before = snapshot(empty_database)
    apply_prefix(empty_database)
    assert snapshot(empty_database) == before
    assert sql(empty_database, "SELECT count(*) FROM rail_migrations.applied") == "7"


def test_foundation_keys_and_checks(database):
    apply_prefix(database, through="0013_evaluation.sql")
    contract(database, "test_foundation_keys_and_checks")


def test_default_roles_have_no_evidence_write(database):
    contract(database, "test_default_roles_have_no_evidence_write")


def test_artifact_hash_and_relative_key(database):
    contract(database, "test_artifact_hash_and_relative_key")


def test_ops_idempotency_partial_index(database):
    contract(database, "test_ops_idempotency_partial_index")


def test_extension_probe_records_outcome(database):
    contract(database, "test_extension_probe_records_outcome")
    print("Extension probe: " + sql(database,
        "SELECT obj_description(oid,'pg_extension') FROM pg_extension WHERE extname='vector'"))


def test_job_queue_and_request_context(database):
    contract(database, "test_job_queue_and_request_context")


def test_preferences_reject_invalid_values(database):
    contract(database, "test_preferences_reject_invalid_values")
