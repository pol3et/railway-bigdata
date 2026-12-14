"""Real manifest migrations and synthetic T publications; no provider stand-ins."""

import hashlib
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from infra.containers.test_support import migrated_test_database


@pytest.fixture(scope="session")
def database_url():
    with migrated_test_database(
        {"DA", "DB", "DC", "T", "S", "G", "R", "J", "H"},
        "postgresql://postgres@127.0.0.1:55440/postgres",
    ) as url:
        yield url


@pytest.fixture
def db(database_url):
    with psycopg.connect(database_url) as connection:
        yield connection
        connection.rollback()


@pytest.fixture
def review(db):
    from railway_engine.review import Review

    user = db.execute(
        "SELECT id FROM app.user_account WHERE platform_role='reviewer'"
    ).fetchone()[0]
    owner = db.execute(
        "SELECT id FROM app.user_account WHERE platform_role='admin'"
    ).fetchone()[0]
    workspace = db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[
        0
    ]
    return Review(db, actor_id=str(owner), workspace_id=str(workspace)), str(user)


def publish_pair(db, right_identifier=None):
    """Publish real canonical records using T; every value here is synthetic."""
    key = "test.h_" + uuid4().hex + "@1"
    db.execute(
        """INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,
        backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,
        network,event_fields,handler,test_ref) VALUES (%s,'acq_writer','cpu','h_test','admin',1,'{}',60,10,
        'test:{id}','{}','{}','none',1,'none','{}','synthetic:handler','db/tests/H')""",
        (key,),
    )
    source = db.execute(
        "INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic H','statistical') RETURNING id",
        (uuid4().hex,),
    ).fetchone()[0]
    storage = None
    if db.execute("SELECT to_regclass('raw.manifest')").fetchone()[0] is not None:
        from io import BytesIO
        from railway_engine.storage import Storage

        from railway_engine.data_root import data_root, default_marker
        root = data_root() / "fixtures/H" / db.info.dbname
        assert Path(default_marker()).is_file()
        root.mkdir(parents=True, exist_ok=True)
        storage = Storage(root, db)
        sha = storage.put(
            BytesIO(b"Synthetic H/EH pair " + str(source).encode()),
            dict(
                source_id=str(source),
                artifact_class="publisher_response",
                durability="original",
                retention_class="original",
                run_id=None,
                media_type="text/plain",
            ),
        )["sha256"]
    else:
        sha = hashlib.sha256(uuid4().bytes).hexdigest()
        db.execute(
            "INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability,source_id,retention_class) VALUES (%s,1,'text/plain',%s,'publisher_response','original',%s,'original')",
            (sha, f"sha256/{sha[:2]}/{sha[2:4]}/{sha}", source),
        )
    fetch = db.execute(
        """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at)
        VALUES (%s,'synthetic','https://example.org/synthetic','{}','manual','http','new_bytes',%s,'2026-01-01') RETURNING id""",
        (source, sha),
    ).fetchone()[0]
    ev = db.execute(
        """INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
        VALUES (%s,'json_pointer','{"pointer":"/synthetic"}',%s,'original_bytes','full','native_verified') RETURNING id""",
        (sha, "e" * 64),
    ).fetchone()[0]
    dataset = db.execute(
        "SELECT core.create_dataset(%s)",
        (
            Jsonb(
                {
                    "source_id": str(source),
                    "publisher_code": "synthetic",
                    "release_lineage": "1",
                    "title": "Synthetic H",
                    "domain": "stats",
                }
            ),
        ),
    ).fetchone()[0]
    edition = db.execute(
        "SELECT core.register_edition(%s)",
        (
            Jsonb(
                {
                    "dataset_id": str(dataset),
                    "edition_key": sha,
                    "first_fetch_id": str(fetch),
                    "captured_basis": "captured",
                    "scope": {},
                    "completeness": "partial",
                }
            ),
        ),
    ).fetchone()[0]
    ids = [str(uuid4()) for _ in range(3)]

    def record(rid, kind, data):
        return {
            "id": rid,
            "kind": kind,
            "lineage_key": rid,
            "evidence_id": str(ev),
            "data": data,
        }

    rows = [
        record(ids[0], "entity", {"entity_type": "project"}),
        record(ids[1], "entity", {"entity_type": "contract"}),
        record(
            ids[2],
            "assertion",
            {
                "subject_id": ids[0],
                "object_id": ids[1],
                "predicate": "has_contract",
                "basis": "inferred",
                "method": "synthetic",
            },
        ),
    ]
    for n, entity_id in enumerate(ids[:2]):
        identifier = {
            "entity_id": entity_id,
            "scheme": "action",
            "namespace": "EU",
            "value": "SYNTHETIC-1",
            "assignment_status": "verified",
        }
        if n == 1 and right_identifier:
            identifier.update(right_identifier)
        rows.append(record(str(uuid4()), "entity_identifier", identifier))
    payload = {"records": rows}
    config = "a" * 64
    if storage is not None:
        from railway_engine.documents.publication.lineage import (
            register_capture_inputs,
            config_digest,
        )

        pin = register_capture_inputs(
            db,
            storage,
            source_id=source,
            sha=sha,
            processor_key=key,
            processor_version="1",
            settings={"fixture": "H/EH-pair", "right_identifier": right_identifier},
            code_path=__file__,
        )
        payload["input_manifest_sha"] = pin
        config = config_digest(config, pin)
    rid = db.execute(
        "SELECT core.start_reading(%s,%s,'1',%s,'primary')", (edition, key, config)
    ).fetchone()[0]
    db.execute("SELECT core.publish_reading(%s,%s)", (rid, Jsonb(payload)))
    return {
        "subject": ids[2],
        "payload": {
            "kind": "pairs",
            "data": {
                "subject_id": ids[0],
                "object_id": ids[1],
                "predicate": "has_contract",
                "subject_label": "Synthetic project",
                "object_label": "Synthetic B0106-01",
                "evidence_ids": [str(ev)],
            },
        },
    }


@pytest.fixture
def pair(db):
    return publish_pair(db)
