"""U1/U10/U14/U17: both transport entry points enforce immutable lineage."""

import pytest
from psycopg import Error
from psycopg.types.json import Json, Jsonb


@pytest.mark.parametrize(
    "entry,adapter", [("publish_reading", Jsonb), ("publish_reading_json", Json)]
)
def test_missing_input_rejected(inputs, db, entry, adapter):
    reading = inputs.reading("a" * 64)
    with pytest.raises(Error, match="input.manifest|INPUT_MANIFEST"):
        with db.transaction():
            db.execute(f"SELECT core.{entry}(%s,%s)", (reading, adapter({})))
    assert (
        db.execute(
            "SELECT status FROM core.reading WHERE id=%s", (reading,)
        ).fetchone()[0]
        == "running"
    )


@pytest.mark.parametrize(
    "entry,adapter", [("publish_reading", Jsonb), ("publish_reading_json", Json)]
)
def test_publication_pins_complete_inputs(inputs, db, entry, adapter):
    sha = inputs.register()
    reading = inputs.reading(sha)
    db.execute(
        f"SELECT core.{entry}(%s,%s)", (reading, adapter(dict(input_manifest_sha=sha)))
    )
    assert db.execute(
        "SELECT input_manifest_sha,status FROM core.reading WHERE id=%s", (reading,)
    ).fetchone() == (sha, "published")
    with pytest.raises(Error):
        with db.transaction():
            db.execute(
                "UPDATE core.reading SET input_manifest_sha=NULL WHERE id=%s",
                (reading,),
            )


def test_foreign_source_manifest_refused(inputs, db):
    sha = inputs.register()
    reading = inputs.reading(sha)
    # A registry row does not grant permission to publish another processor's recipe.
    other = inputs.body()
    other["recipe"]["processor_key"] = "other@1"
    wrong = inputs.register(other)
    with pytest.raises(Error):
        with db.transaction():
            db.execute(
                "SELECT core.publish_reading(%s,%s)",
                (reading, Jsonb(dict(input_manifest_sha=wrong))),
            )


def test_reader_cannot_register(inputs, db):
    from railway_engine.storage.manifests import canonical_bytes

    with pytest.raises(Error):
        with db.transaction():
            db.execute("SET LOCAL ROLE rail_document_reader")
            db.execute(
                "SELECT raw.register_manifest('input_manifest',%s)",
                (canonical_bytes(inputs.body()),),
            )


def test_historical_audit_never_fabricates_inputs(inputs, db):
    from railway_engine.documents.publication.cli import audit

    # A running reading without a manifest is not historical published evidence.
    reading = inputs.reading("d" * 64)
    result = audit(db)
    assert result["unproven_published"] == []
    assert result["running_without_inputs"] == [str(reading)]


def test_backfill_is_admin_audited_and_preserves_clocks(store):
    import json
    from pathlib import Path
    import psycopg
    from infra.containers.test_support import migrated_test_database
    from infra.containers.platform_ops import ROOT, migrate
    from tests.engine.EI.conftest import Inputs
    from railway_engine.storage import Storage
    from railway_engine.documents.publication.cli import audit, backfill

    owners = {
        m["owner"]
        for m in json.loads((ROOT / "contracts/migrations.json").read_text())[
            "migrations"
        ]
    } - {"EI", "EP"}
    with migrated_test_database(
        owners, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        with psycopg.connect(url) as db:
            storage = Storage(store.root, db, mount_marker=store.marker)
            fixture = Inputs(db, storage)
            rd = fixture.reading("e" * 64)
            db.execute("SELECT core.publish_reading(%s,%s)", (rd, Jsonb({})))
            original = db.execute(
                "SELECT to_jsonb(r) FROM core.reading r WHERE id=%s", (rd,)
            ).fetchone()[0]
            db.commit()
            migrate(ROOT, url, owners=None)
            assert audit(db)["unproven_published"] == [str(rd)]
            sha = fixture.register()
            workspace = str(
                db.execute("SELECT id FROM app.workspace LIMIT 1").fetchone()[0]
            )
            db.commit()
            mapping = [dict(reading_id=str(rd), input_manifest_sha=sha)]
            with db.transaction():
                db.execute("SET LOCAL ROLE admin_ops")
                backfill(
                    db,
                    storage,
                    mapping,
                    apply=False,
                    context={"workspace_id": workspace},
                    reason="Synthetic proven mapping",
                )
            assert audit(db)["unproven_published"] == [str(rd)]
            with db.transaction():
                db.execute("SET LOCAL ROLE admin_ops")
                backfill(
                    db,
                    storage,
                    mapping,
                    apply=True,
                    context={"workspace_id": workspace},
                    reason="Synthetic proven mapping",
                )
            db.execute("RESET ROLE")
            current = db.execute(
                "SELECT to_jsonb(r) FROM core.reading r WHERE id=%s", (rd,)
            ).fetchone()[0]
            assert current.pop("input_manifest_sha") == sha
            assert current == original
            assert (
                db.execute(
                    "SELECT count(*) FROM ops.admin_action WHERE action='reading.attach_inputs'"
                ).fetchone()[0]
                == 1
            )


@pytest.mark.parametrize(
    "field,value", [("role", None), ("member_path", 12), ("processor_version", 7)]
)
def test_sql_registry_rejects_malformed_input_types(inputs, db, field, value):
    from io import BytesIO
    from railway_engine.storage.manifests import canonical_bytes

    body = inputs.body()
    if field == "processor_version":
        body["recipe"][field] = value
    else:
        body["inputs"][0][field] = value
    raw = canonical_bytes(body)
    inputs.store.put(
        BytesIO(raw),
        dict(
            source_id=str(inputs.source),
            artifact_class="input_manifest",
            durability="unique_derived",
            retention_class="unique_derived",
            media_type="application/json",
            run_id=None,
        ),
    )
    with pytest.raises(Error), db.transaction():
        db.execute("SELECT raw.register_manifest('input_manifest',%s)", (raw,))


def test_input_manifest_must_include_edition_capture(inputs, db):
    body = inputs.body()
    body["inputs"][0]["sha256"] = inputs.put(b"Unrelated synthetic bytes")
    sha = inputs.register(body)
    reading = inputs.reading(sha)
    with pytest.raises(Error, match="capture|INPUT_MANIFEST"), db.transaction():
        db.execute(
            "SELECT core.publish_reading(%s,%s)",
            (reading, Jsonb(dict(input_manifest_sha=sha))),
        )
