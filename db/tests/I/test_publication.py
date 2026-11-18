from decimal import Decimal

import pytest

from railway_engine.seed_import import import_seed, prepare


def counts(db):
    return db.execute("""SELECT (SELECT count(*) FROM core.record), (SELECT count(*) FROM core.reading),
      (SELECT count(*) FROM raw.artifact),(SELECT count(*) FROM raw.fetch),
      (SELECT count(*) FROM ops.admin_action),(SELECT count(*) FROM review.proposal)""").fetchone()


def test_import_rerun_no_effect(db, store, manifest):
    prepared = prepare(manifest)
    first = import_seed(db, store, prepared)
    before = counts(db)
    second = import_seed(db, store, prepared)
    assert first == second
    assert counts(db) == before
    assert len(first["accounting"]) == 404
    assert (
        db.execute(
            "SELECT count(*) FROM entity.entity_identifier WHERE scheme='legacy_seed'"
        ).fetchone()[0]
        == 404
    )
    assert db.execute("SELECT count(*) FROM stats.observation").fetchone()[0] == 585
    assert db.execute(
        "SELECT sum(amount) FILTER (WHERE balance_role='after') - sum(amount) FILTER (WHERE balance_role='before') FROM fact.money_flow"
    ).fetchone()[0] == Decimal("2997158.55")
    assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 0
    assert (
        db.execute(
            "SELECT count(*) FROM fact.assertion WHERE method='legacy_rule' AND score IS NULL"
        ).fetchone()[0]
        == 4
    )
    assert (
        db.execute(
            "SELECT count(*) FROM review.proposal WHERE probability IS NULL AND raw_score IS NULL"
        ).fetchone()[0]
        == 4
    )
    assert (
        db.execute(
            "SELECT count(*) FROM core.record r JOIN stats.observation o ON o.id=r.id WHERE r.known_from_basis='inherited_unverified'"
        ).fetchone()[0]
        == 102
    )
    assert (
        db.execute(
            "SELECT max(value_date)-min(value_date) FROM fact.statement WHERE property_code='opening_date'"
        ).fetchone()[0]
        == 0
    )
    for sha in prepared.artifacts:
        with store.open(
            sha,
            {
                "purpose": "test",
                "actor_context": {"workspace_id": first["workspace_id"]},
            },
        ) as stream:
            assert stream.read() == prepared.artifacts[sha]["bytes"]


def test_import_rolls_back_every_row(db, store, manifest, monkeypatch):
    from railway_engine.db.time import CanonicalWriter

    before = counts(db)

    def fail(*args, **kwargs):
        raise RuntimeError("synthetic publication crash")

    monkeypatch.setattr(CanonicalWriter, "publish_reading", fail)
    with pytest.raises(RuntimeError, match="synthetic"):
        import_seed(db, store, prepare(manifest))
    assert counts(db) == before


def test_receipt_rejects_untrusted_role(db):
    db.execute("SET LOCAL ROLE rail_record_reader")
    with pytest.raises(Exception, match="permission denied"):
        db.execute("SELECT ops.seed_import_receipt(%s)", ("0" * 64,))


def test_handoff_is_only_registered_as_archival_artifact(db, store, manifest):
    import hashlib

    data = b"id,value\nold-unverified,987654321\n"
    prepared = prepare(manifest)
    receipt = import_seed(
        db,
        store,
        prepared,
        handoff={"sha256": hashlib.sha256(data).hexdigest(), "bytes": data},
    )
    assert db.execute("SELECT count(*) FROM stats.observation").fetchone()[0] == 585
    assert db.execute(
        "SELECT artifact_class,retention_class FROM raw.artifact WHERE sha256=%s",
        (receipt["handoff_sha"],),
    ).fetchone() == ("legacy_export", "unique_derived")
    assert (
        db.execute(
            "SELECT count(*) FROM raw.evidence WHERE artifact_sha=%s",
            (receipt["handoff_sha"],),
        ).fetchone()[0]
        == 0
    )


def test_source_and_system_clocks_are_preserved(db, store, manifest):
    import_seed(db, store, prepare(manifest))
    captured, basis, recorded, published = (
        db.execute("""SELECT r.known_from,r.known_from_basis,r.recorded_at,rd.published_at
        FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id JOIN core.edition e ON e.id=rd.edition_id
        JOIN core.dataset d ON d.id=e.dataset_id WHERE d.publisher_code='rail_go_total' AND r.kind='observation' LIMIT 1""").fetchone()
    )
    assert captured.isoformat() == "2026-11-10T21:34:32.856341+00:00"
    assert basis == "inherited" and recorded == published and recorded > captured
    assert db.execute("SELECT count(*) FROM review.verdict").fetchone()[0] == 0
    assert (
        db.execute(
            "SELECT count(*) FROM core.record r JOIN fact.assertion a ON a.id=r.id WHERE r.known_from_basis='derived'"
        ).fetchone()[0]
        == 4
    )


def test_imported_series_supports_revision_and_reparse_asof(db, store, manifest):
    import hashlib
    import io

    from railway_engine.db.time import CanonicalWriter

    import_seed(db, store, prepare(manifest))
    writer = CanonicalWriter(db)
    source = db.execute(
        "SELECT id FROM raw.source WHERE source_key='legacy:rail_go_total'"
    ).fetchone()[0]
    dataset = db.execute(
        # The catalogue also seeds rail_go_total under its own publisher source.
        "SELECT id FROM core.dataset WHERE publisher_code='rail_go_total' AND source_id=%s",
        (source,),
    ).fetchone()[0]
    series = writer.create_series(
        {
            "dataset_id": str(dataset),
            "series_key": "synthetic-asof-fixture",
            "dimensions": {"freq": "A"},
            "unit_code": "TEST",
        }
    )

    def publish(value, day, version, edition=None):
        if edition is None:
            held = store.put(
                io.BytesIO(('{"value":' + value + "}").encode()),
                {
                    "source_id": str(source),
                    "artifact_class": "publisher_response",
                    "durability": "original",
                    "retention_class": "original",
                    "run_id": None,
                    "media_type": "application/json",
                },
            )
            sha = held["sha256"]
            fetch = db.execute(
                """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at)
                VALUES (%s,'synthetic revision','urn:test:synthetic','{}','manual','local_import','new_bytes',%s,%s) RETURNING id""",
                (source, sha, day),
            ).fetchone()[0]
            edition = writer.register_edition(
                {
                    "dataset_id": str(dataset),
                    "edition_key": "synthetic:" + day,
                    "first_fetch_id": str(fetch),
                    "captured_basis": "captured",
                    "scope": {},
                    "completeness": "partial",
                }
            )
            evidence = db.execute(
                """INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
                VALUES (%s,'json_pointer','{"pointer":"/value"}',%s,'original_bytes','full','native_verified') RETURNING id""",
                (sha, hashlib.sha256(b"/value").hexdigest()),
            ).fetchone()[0]
        else:
            evidence = db.execute(
                """SELECT ev.id FROM raw.evidence ev JOIN raw.fetch f ON f.artifact_sha=ev.artifact_sha
                JOIN core.edition e ON e.first_fetch_id=f.id WHERE e.id=%s""",
                (edition,),
            ).fetchone()[0]
        from railway_engine.documents.publication.lineage import (
            register_capture_inputs,
            config_digest,
        )

        sha = db.execute(
            "SELECT f.artifact_sha FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id WHERE e.id=%s",
            (edition,),
        ).fetchone()[0]
        pin = register_capture_inputs(
            db,
            store,
            source_id=source,
            sha=sha,
            processor_key="seed.import@1",
            processor_version=version,
            settings={"fixture": "I-reparse", "synthetic_value": value},
            code_path=__file__,
        )
        reading = writer.start_reading(
            edition, "seed.import@1", version, config_digest("a" * 64, pin)
        )
        result = writer.publish_reading(
            reading,
            {
                "input_manifest_sha": pin,
                "observations": [
                    {
                        "series_id": str(series),
                        "period_key": "2024",
                        "value_num": value,
                        "value_raw": value,
                        "value_status": "observed",
                        "evidence_id": str(evidence),
                    }
                ],
            },
        )
        return edition, result["published_at"]

    _first, r1 = publish("100", "2026-01-01", "synthetic-1")
    second, r2 = publish("98", "2026-02-01", "synthetic-1")
    assert writer.observations_at([series], source_asof="2026-01-15")[0][
        "value_num"
    ] == Decimal(100)
    assert writer.observations_at([series], source_asof="2026-02-15")[0][
        "value_num"
    ] == Decimal(98)
    assert writer.observations_at([series], source_asof="2026-02-15", system_asof=r1)[
        0
    ]["value_num"] == Decimal(100)
    publish("98.0000000000000000001", "2026-02-01", "synthetic-2", second)
    assert writer.observations_at([series], source_asof="2026-02-15", system_asof=r2)[
        0
    ]["value_num"] == Decimal(98)
    assert writer.observations_at([series], source_asof="2026-02-15")[0][
        "value_num"
    ] == Decimal("98.0000000000000000001")


def test_concurrent_import_reuses_committed_receipt(store, manifest):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    import psycopg

    from infra.containers.test_support import migrated_test_database
    from railway_engine.storage import Storage

    prepared = prepare(manifest)
    with (
        migrated_test_database(
            None,
            "postgresql://postgres@127.0.0.1:55449/postgres",
        ) as url,
        psycopg.connect(url) as first,
    ):
        first.execute("BEGIN")
        receipt = import_seed(first, Storage(store.root, first), prepared)
        started = threading.Event()
        backend = []

        def competing():
            with psycopg.connect(url) as second:
                backend.append(second.info.backend_pid)
                started.set()
                return import_seed(second, Storage(store.root, second), prepared)

        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(competing)
            assert started.wait(5)
            deadline = time.monotonic() + 5
            try:
                while not first.execute(
                    "SELECT EXISTS(SELECT FROM pg_locks WHERE pid=%s AND locktype='advisory' AND NOT granted)",
                    (backend[0],),
                ).fetchone()[0]:
                    assert time.monotonic() < deadline and not pending.done(), (
                        "competing import never waited on manifest lock"
                    )
                    time.sleep(0.01)
            finally:
                first.commit()
            assert pending.result(timeout=15) == receipt
        assert (
            first.execute(
                "SELECT count(*) FROM ops.admin_action WHERE action='seed.import'"
            ).fetchone()[0]
            == 1
        )
        assert (
            first.execute("SELECT count(*) FROM stats.observation").fetchone()[0] == 585
        )


def test_derived_evidence_is_not_original_and_dates_keep_precision(db, store, manifest):
    import_seed(db, store, prepare(manifest))
    assert (
        db.execute("""SELECT DISTINCT ev.retention FROM raw.evidence ev JOIN core.record r ON r.evidence_id=ev.id
        JOIN stats.observation o ON o.id=r.id WHERE r.known_from_basis='inherited_unverified'""").fetchall()
        == [("transcription",)]
    )
    dates = db.execute("""SELECT d.publisher_code,e.publisher_released_at::text,e.publisher_released_precision
        FROM core.edition e JOIN core.dataset d ON d.id=e.dataset_id WHERE d.publisher_code IN ('oebb-announcement','semmering-condition') ORDER BY d.publisher_code""").fetchall()
    assert dates == [
        ("oebb-announcement", "2025-05-27 00:00:00+00", "day"),
        ("semmering-condition", "2026-10-01 00:00:00+00", "month"),
    ]


def test_pending_relations_use_h_contract_and_label_space(db, store, manifest):
    from railway_engine.review import validate

    import_seed(db, store, prepare(manifest))
    items = db.execute("""SELECT i.payload,p.label,k.label_space FROM review.item i JOIN review.proposal p ON p.item_id=i.id
        JOIN review.item_kind k ON k.key=i.kind WHERE p.reason_code='legacy_rule' """).fetchall()
    assert len(items) == 4
    for payload, label, label_space in items:
        validate("review-bundle", payload, "#/$defs/Payload")
        assert label in label_space
    assert db.execute(
        "SELECT DISTINCT status FROM fact.link_status_at('infinity')"
    ).fetchall() == [("undecided",)]


@pytest.fixture
def database():
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        yield url
