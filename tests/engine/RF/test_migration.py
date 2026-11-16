from pathlib import Path

import psycopg


def test_refresh_appends_to_grouping_and_repeat_application_preserves_it():
    from infra.containers.platform_ops import migrate
    from infra.containers.test_support import migrated_test_database

    root = Path(__file__).resolve().parents[3]
    with migrated_test_database(None, "postgresql://postgres@127.0.0.1:55430/postgres",
                                through="0043b_stats_group_visibility.sql") as url:
        with psycopg.connect(url, autocommit=True) as db:
            assert db.execute("SELECT to_regclass('ops.refresh_schedule')").fetchone()[0] is None
            before = db.execute("SELECT * FROM rail_migrations.applied ORDER BY position").fetchall()
            migrate(root, url)
            migrate(root, url)
            assert db.execute("SELECT to_regclass('ops.refresh_schedule')").fetchone()[0] is not None
            after = db.execute("SELECT * FROM rail_migrations.applied ORDER BY position").fetchall()
            assert after[:len(before)] == before
            assert "0041a_refresh_schedule.sql" in [row[0] for row in after[len(before):]]
