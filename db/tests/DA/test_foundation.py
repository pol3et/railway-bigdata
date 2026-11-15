"""Execute DA SQL contracts against a disposable Compose Postgres database.

Run: .venv/bin/python -m pytest -q db/tests/DA
Start/stop: docker compose -p eng-da -f db/tests/DA/compose.yaml up -d --wait
           docker compose -p eng-da -f db/tests/DA/compose.yaml down -v
Only the explicitly listed prefix is applied. The runner/version table here is
a test stand-in, not a second production migration runner.
"""

import hashlib
import json
import subprocess
import uuid
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
COMPOSE = ["docker", "compose", "-p", "eng-da", "-f", str(HERE / "compose.yaml")]
PREFIX = json.loads((HERE / "manifest-prefix.json").read_text())["migrations"]


def command(*args, input=None):
    result = subprocess.run(
        [*COMPOSE, "exec", "-T", "db", *args],
        input=input, text=True, capture_output=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


def sql(database, statement):
    return command("psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres",
                   "-d", database, input=statement)


def apply_prefix(database):
    sql(database, """
        CREATE SCHEMA IF NOT EXISTS da_test_migration;
        CREATE TABLE IF NOT EXISTS da_test_migration.version (
            name text PRIMARY KEY, digest text NOT NULL,
            applied_at timestamptz NOT NULL DEFAULT now()
        );
    """)
    for name in PREFIX:
        path = ROOT / "db" / "migrations" / name
        assert path.is_file(), f"Missing foundation migration: {name}"
        content = path.read_text()
        digest = hashlib.sha256(content.encode()).hexdigest()
        old = sql(database, f"SELECT digest FROM da_test_migration.version WHERE name='{name}'")
        if old:
            assert old == digest, f"Previously applied migration changed: {name}"
            continue
        sql(database, "BEGIN;\n" + content + f"""
            INSERT INTO da_test_migration.version(name,digest) VALUES ('{name}','{digest}');
            COMMIT;
        """)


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
    assert sql(empty_database, "SELECT count(*) FROM da_test_migration.version") == "7"


def test_foundation_keys_and_checks(database):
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
