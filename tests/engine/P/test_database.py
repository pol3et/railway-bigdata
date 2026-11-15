"""Real Postgres tests. Each creates and removes its own synthetic database."""

import json
import os
import uuid

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
import pytest

from test_platform import platform


@pytest.fixture
def database():
    url = os.environ.get("RAIL_TEST_DATABASE_URL")
    if not url:
        pytest.skip("RAIL_TEST_DATABASE_URL not supplied; real database check not run")
    name = "p_fixture_" + uuid.uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    parts = conninfo_to_dict(url)
    parts["dbname"] = name
    try:
        yield make_conninfo(**parts)
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def fixture_migrations(root):
    migrations = root / "db/migrations"
    migrations.mkdir(parents=True)
    (migrations / "0002_first.sql").write_text("CREATE TABLE p_fixture (n int PRIMARY KEY);")
    (migrations / "0001_second.sql").write_text("INSERT INTO p_fixture VALUES (42);")
    path = root / "contracts/migrations.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"migrations": [
        {"file": "0002_first.sql", "owner": "P-test"},
        {"file": "0001_second.sql", "owner": "P-test"}]}))
    return path


def test_extension_probe_records_builtin_fallback(database):
    result = platform().probe_extensions(database)
    assert result["vector"] == "pass"
    assert result["uuidv7"] == "pass"
    assert result["bm25_probe"] == "fail"
    assert result["keyword_engine"] == "builtin"


def test_shared_server_migrates_separate_databases_and_runs_bodies_concurrently(database):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from infra.containers.test_support import migrated_test_database

    barrier = Barrier(2)
    owners = {"DA", "DB", "DC", "T", "S", "G", "R", "J"}

    def run(value):
        with migrated_test_database(owners, database) as url:
            with psycopg.connect(url, autocommit=True) as db:
                name = db.execute('SELECT current_database()').fetchone()[0]
                db.execute('CREATE TABLE public.parallel_probe(value integer)')
                db.execute('INSERT INTO public.parallel_probe VALUES (%s)', (value,))
                # Both bodies must be active: a setup lock held across yield
                # would deadlock here instead of allowing independent tests.
                barrier.wait(timeout=15)
                assert db.execute('SELECT value FROM public.parallel_probe').fetchall() == [(value,)]
                return name

    with ThreadPoolExecutor(max_workers=2) as pool:
        names = list(pool.map(run, [1, 2]))
    assert len(set(names)) == 2
    with psycopg.connect(os.environ['RAIL_TEST_DATABASE_URL']) as admin:
        assert admin.execute('SELECT datname FROM pg_database WHERE datname=ANY(%s)', (names,)).fetchall() == []


def test_migrations_run_manifest_order_and_are_idempotent(tmp_path, database):
    fixture_migrations(tmp_path)
    ops = platform()
    ops.migrate(tmp_path, database)
    ops.migrate(tmp_path, database)
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT n FROM p_fixture").fetchall() == [(42,)]
        assert conn.execute("SELECT count(*) FROM rail_migrations.applied").fetchone() == (2,)


def test_selected_migrations_use_real_runner_history(tmp_path, database):
    path = fixture_migrations(tmp_path)
    data = json.loads(path.read_text())
    data["migrations"].insert(1, {"file": "missing_future.sql", "owner": "future"})
    path.write_text(json.dumps(data))
    ops = platform()
    ops.migrate(tmp_path, database, owners={"P-test"})
    ops.migrate(tmp_path, database, owners={"P-test"})
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT n FROM p_fixture").fetchall() == [(42,)]
        assert conn.execute("SELECT file,position FROM rail_migrations.applied ORDER BY position").fetchall() == [
            ("0002_first.sql", 0), ("0001_second.sql", 1)]


def test_migration_failure_rolls_back_step_and_its_metadata(tmp_path, database):
    path = fixture_migrations(tmp_path)
    data = json.loads(path.read_text())
    data["migrations"].append({"file": "0003_fail.sql", "owner": "P-test"})
    path.write_text(json.dumps(data))
    (tmp_path / "db/migrations/0003_fail.sql").write_text(
        "INSERT INTO p_fixture VALUES (43); SELECT 1/0;")
    with pytest.raises(psycopg.errors.DivisionByZero):
        platform().migrate(tmp_path, database)
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT n FROM p_fixture").fetchall() == [(42,)]
        assert conn.execute("SELECT count(*) FROM rail_migrations.applied").fetchone() == (2,)


def test_applied_migration_checksum_cannot_change(tmp_path, database):
    fixture_migrations(tmp_path)
    ops = platform()
    ops.migrate(tmp_path, database)
    (tmp_path / "db/migrations/0002_first.sql").write_text("SELECT 999;")
    with pytest.raises(ValueError, match="changed"):
        ops.migrate(tmp_path, database)


def test_applied_migration_order_cannot_change(tmp_path, database):
    path = fixture_migrations(tmp_path)
    ops = platform()
    ops.migrate(tmp_path, database)
    data = json.loads(path.read_text())
    data["migrations"].reverse()
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="reordered"):
        ops.migrate(tmp_path, database)


def test_invalid_history_cannot_execute_new_migrations(tmp_path, database):
    path = fixture_migrations(tmp_path)
    ops = platform()
    ops.migrate(tmp_path, database)
    data = json.loads(path.read_text())
    data["migrations"].insert(0, {"file": "0000_forbidden.sql", "owner": "P-test"})
    path.write_text(json.dumps(data))
    (tmp_path / "db/migrations/0000_forbidden.sql").write_text("CREATE TABLE p_forbidden (n int);")
    with pytest.raises(ValueError, match="reordered"):
        ops.migrate(tmp_path, database)
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT to_regclass('p_forbidden')").fetchone() == (None,)


def test_migrations_cannot_escape_runner_transaction(tmp_path, database):
    path = fixture_migrations(tmp_path)
    data = json.loads(path.read_text())
    data["migrations"] = [{"file": "0003_escape.sql", "owner": "P-test"}]
    path.write_text(json.dumps(data))
    (tmp_path / "db/migrations/0003_escape.sql").write_text(
        "CREATE TABLE p_forbidden (n int); /* transaction escape */ COMMIT; SELECT 1/0;")
    with pytest.raises(ValueError, match="transaction"):
        platform().migrate(tmp_path, database)
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT to_regclass('p_forbidden')").fetchone() == (None,)


def test_quoted_function_bodies_keep_their_begin_and_end(tmp_path, database):
    path = fixture_migrations(tmp_path)
    data = json.loads(path.read_text())
    data["migrations"].append({"file": "0003_block.sql", "owner": "P-test"})
    path.write_text(json.dumps(data))
    (tmp_path / "db/migrations/0003_block.sql").write_text(
        "DO $$ BEGIN PERFORM 'COMMIT'; INSERT INTO p_fixture VALUES (43); END $$;")
    platform().migrate(tmp_path, database)
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT n FROM p_fixture ORDER BY n").fetchall() == [(42,), (43,)]
