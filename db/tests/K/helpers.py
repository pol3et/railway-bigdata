from io import BytesIO
from pathlib import Path
from uuid import uuid4

from railway_engine.acquisition.stats import (
    parse_bytes,
    prepare_sources,
    publish_batch,
    register_processor,
)
from railway_engine.storage import Storage

ROOT = Path(__file__).resolve().parents[3]


def publish_sources(db, tmp_path):
    ensure_publication_schema(db)
    prepare_sources(db)
    register_processor(db)
    marker = tmp_path / "README.md"
    marker.write_text("Synthetic test mount; small public publisher fixtures")
    (tmp_path / "raw").mkdir()
    store = Storage(tmp_path / "raw", db, mount_marker=marker)
    for code, path, source_key in [
        (
            "rail_pa_total",
            ROOT / "tests/fixtures/K/rail_pa_total.csv",
            "eurostat-statistics",
        ),
        (
            "rail_pa_quartal",
            ROOT / "tests/fixtures/K/rail_pa_quartal.csv",
            "eurostat-statistics",
        ),
        ("sza0016", ROOT / "tests/fixtures/A/national.csv", "ksh-statistics"),
        ("rail_go_total", ROOT / "tests/fixtures/K/rail_go_total.csv", "eurostat-statistics"),
    ]:
        data = path.read_bytes()
        source = db.execute(
            "SELECT id FROM raw.source WHERE source_key=%s", (source_key,)
        ).fetchone()[0]
        artifact = store.put(
            BytesIO(data),
            {
                "source_id": str(source),
                "artifact_class": "publisher_response",
                "durability": "original",
                "retention_class": "original",
                "run_id": None,
                "media_type": "text/csv",
            },
        )
        fetch = db.execute(
            """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
            VALUES (%s,%s,'https://example.test/publisher-fixture','{}','manual','http','new_bytes',%s) RETURNING id""",
            (source, code, artifact["sha256"]),
        ).fetchone()[0]
        from railway_engine.documents.publication.lineage import register_capture_inputs
        from railway_engine.acquisition.stats.parser import VERSION

        pin = register_capture_inputs(
            db,
            store,
            source_id=source,
            sha=artifact["sha256"],
            processor_key="acq.stats_parse@1",
            processor_version=VERSION,
            settings={"dataset": code, "fixture": "K-direct-parser"},
            code_path=__file__,
        )
        publish_batch(
            db,
            parse_bytes(data, code),
            source_id=source,
            fetch_id=fetch,
            input_manifest_sha=pin,
        )

    # Use the same retained original-byte import as quickstart for explicit profiles.
    import gzip
    import json
    from railway_engine.acquisition.stats.intake import import_manifest
    for code in ('rail_if_line_tr', 'sza0030'):
        fixture = ROOT / 'tests/fixtures/A' / code
        package = json.loads((fixture / 'manifest.json').read_text())
        for capture in package['captures']:
            name = 'data.csv.gz' if capture['item_key'].endswith(':data') else 'structure.xml.gz'
            store.put(BytesIO(gzip.decompress((fixture / name).read_bytes())),
                      dict(source_id=package['recipe']['source']['source_id'],
                           artifact_class='publisher_response', durability='original',
                           retention_class='original', run_id=None, media_type=capture['media_type']))
        import_manifest(db, store, package, actor_context=actor(db))


def actor(db):
    return {
        "actor_id": str(
            db.execute(
                "SELECT id FROM app.user_account WHERE display_name='Project owner'"
            ).fetchone()[0]
        ),
        "workspace_id": str(
            db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]
        ),
        "request_id": str(uuid4()),
        "reason": "Fixture-only project-lead acceptance",
    }


def publish_project_alias(db, tmp_path, entity_type="project", role="primary"):
    """Synthetic identity through real R storage and T publication."""
    from railway_engine.db.time import CanonicalWriter

    marker = tmp_path / "README.md"
    marker.write_text("Synthetic test mount")
    raw = tmp_path / "alias-raw"
    raw.mkdir(exist_ok=True)
    store = Storage(raw, db, mount_marker=marker)
    source = db.execute(
        "SELECT id FROM raw.source WHERE source_key='eurostat-statistics'"
    ).fetchone()[0]
    artifact = store.put(
        BytesIO(b"Synthetic Koralmbahn alias test " + uuid4().hex.encode()),
        {
            "source_id": str(source),
            "artifact_class": "publisher_response",
            "durability": "original",
            "retention_class": "original",
            "run_id": None,
            "media_type": "text/plain",
        },
    )
    fetch = db.execute(
        """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
        VALUES (%s,%s,'https://example.test/synthetic-project','{}','manual','http','new_bytes',%s) RETURNING id""",
        (source, uuid4().hex, artifact["sha256"]),
    ).fetchone()[0]
    writer = CanonicalWriter(db)
    dataset = writer.create_dataset(
        {
            "source_id": str(source),
            "publisher_code": "synthetic-" + uuid4().hex,
            "release_lineage": "1",
            "title": "Synthetic alias fixture",
            "domain": "registry",
        }
    )
    edition = writer.register_edition(
        {
            "dataset_id": str(dataset),
            "edition_key": artifact["sha256"],
            "first_fetch_id": str(fetch),
            "captured_basis": "captured",
            "scope": {},
            "completeness": "partial",
        }
    )
    reading = writer.start_reading(
        edition, "acq.stats_parse@1", "alias-test", "a" * 64, role=role
    )
    from railway_engine.documents.publication.lineage import register_capture_inputs

    pin = register_capture_inputs(
        db,
        store,
        source_id=source,
        sha=artifact["sha256"],
        processor_key="acq.stats_parse@1",
        processor_version="alias-test",
        settings={"fixture": "K-alias"},
        code_path=__file__,
    )
    entity_id = str(uuid4())
    evidence_id = str(uuid4())
    writer.publish_reading(
        reading,
        {
            "input_manifest_sha": pin,
            "evidence": [
                {
                    "id": evidence_id,
                    "artifact_sha": artifact["sha256"],
                    "selector_type": "json_pointer",
                    "selector": {"pointer": "/synthetic"},
                    "selector_digest": "f" * 64,
                    "retention": "original_bytes",
                    "display": "full",
                    "strength": "native_verified",
                }
            ],
            "records": [
                {
                    "id": entity_id,
                    "kind": "entity",
                    "lineage_key": "project",
                    "evidence_id": evidence_id,
                    "data": {"entity_type": entity_type},
                },
                {
                    "kind": "entity_name",
                    "lineage_key": "alias",
                    "evidence_id": evidence_id,
                    "data": {
                        "entity_id": entity_id,
                        "name": "Koralmbahn",
                        "language": "de",
                        "name_kind": "alias",
                    },
                },
            ],
        },
    )
    return entity_id


def ensure_publication_schema(db):
    """Older consumers of this shared fixture need the full manifest schema."""
    if db.execute("SELECT to_regclass('raw.manifest')").fetchone()[0] is None:
        from infra.containers.platform_ops import migrate

        import json

        applied = {r[0] for r in db.execute("SELECT file FROM rail_migrations.applied")}
        entries = json.loads((ROOT / "contracts/migrations.json").read_text())[
            "migrations"
        ]
        owners = {v["owner"] for v in entries if v["file"] in applied} | {
            "TC",
            "EI",
            "EP",
        }
        migrate(ROOT, db.info.dsn, owners=owners)
