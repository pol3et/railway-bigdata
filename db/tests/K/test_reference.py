import psycopg
import pytest


def test_reference_migrates_without_captures(db):
    assert db.execute("SELECT count(*) FROM catalog.metric").fetchone()[0] == 4
    assert db.execute("SELECT count(*) FROM catalog.metric_binding").fetchone()[0] == 8
    assert db.execute("SELECT count(*) FROM core.edition").fetchone()[0] == 0
    assert (
        db.execute(
            "SELECT count(*) FROM catalog.metric_binding WHERE status='accepted'"
        ).fetchone()[0]
        == 0
    )
    rows = db.execute("""SELECT d.publisher_code,b.native_filter,b.frequency,
        b.conversion_scale,s.unit_code,s.scale_to_base FROM catalog.metric_binding b
        JOIN core.dataset d ON d.id=b.dataset_id
        JOIN catalog.column_semantics s ON s.id=b.semantics_id
        WHERE b.binding_key='ksh.sza0016.mio_pas'""").fetchone()
    assert rows == (
        "sza0016",
        {"freq": "A", "unit": "MIO_PAS"},
        "A",
        1000,
        "THS_PAS",
        1000,
    )


def test_unaccepted_reference_is_not_readable(db):
    db.execute("SET LOCAL ROLE rail_catalog_reader")
    snapshot = db.execute(
        "SELECT catalog.read_reference(statement_timestamp(),statement_timestamp())"
    ).fetchone()[0]
    assert all(
        snapshot[k] == []
        for k in (
            "metrics",
            "bindings",
            "policies",
            "terms",
            "series",
            "observations",
            "projects",
        )
    )
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("SELECT * FROM catalog.metric_binding")


def test_seed_rules_prevent_automatic_population_splice(db):
    rows = db.execute("""SELECT b.binding_key,r.use_when FROM catalog.preference_rule r
        JOIN catalog.metric_binding b ON b.id=r.binding_id ORDER BY b.binding_key""").fetchall()
    assert len(rows) == 8
    assert all(
        use == ("named_only" if name.startswith("ksh.") else "always")
        for name, use in rows
    )
    classes = db.execute(
        "SELECT count(DISTINCT comparability_class) FROM catalog.metric_binding"
    ).fetchone()[0]
    assert classes == 8


def test_seed_has_multilingual_metrics_geographies_and_project(db):
    assert (
        db.execute(
            "SELECT count(*) FROM catalog.term WHERE target_kind='entity_type' AND target_key='project:koralm'"
        ).fetchone()[0]
        >= 3
    )
    languages = {row[0] for row in db.execute(
        "SELECT DISTINCT language FROM catalog.term ORDER BY language"
    ).fetchall()}
    assert {"de", "en", "hu"} <= languages
    # Retained geographies also carry their standard native language names.
    assert {"fr", "el", "nl"} <= languages
    import json
    from infra.containers.platform_ops import ROOT
    reviewed = json.loads((ROOT / 'config/catalogue/geographies.json').read_text())
    assert {row[0] for row in db.execute(
        "SELECT DISTINCT target_key FROM catalog.term WHERE target_kind='code'"
    ).fetchall()} == {geo['code'] for geo in reviewed['geographies']}


def test_manifest_replay_preserves_reference_and_history(database):
    from infra.containers.platform_ops import ROOT, migrate

    with psycopg.connect(database) as conn:
        before = conn.execute(
            "SELECT file,sha256,applied_at FROM rail_migrations.applied ORDER BY position"
        ).fetchall()
        ids = conn.execute(
            "SELECT id FROM catalog.metric_binding ORDER BY binding_key"
        ).fetchall()
    migrate(
        ROOT, database, owners={"DA", "DB", "DC", "T", "S", "G", "R", "J", "H", "K"}
    )
    with psycopg.connect(database) as conn:
        assert (
            conn.execute(
                "SELECT file,sha256,applied_at FROM rail_migrations.applied ORDER BY position"
            ).fetchall()
            == before
        )
        assert (
            conn.execute(
                "SELECT id FROM catalog.metric_binding ORDER BY binding_key"
            ).fetchall()
            == ids
        )
