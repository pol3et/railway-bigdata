"""Real database and T9 bytes; all inputs are explicitly synthetic."""

import hashlib
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import psycopg
from psycopg.types.json import Jsonb
import pytest

from infra.containers.test_support import migrated_test_database
from railway_engine.storage import Storage


@pytest.fixture(scope="session")
def database():
    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        yield url


@pytest.fixture
def db(database):
    with psycopg.connect(database) as connection:
        yield connection
        connection.rollback()


@pytest.fixture
def store(db):
    marker = Path(
        os.environ.get("RAIL_MOUNT_MARKER", str(Path.home() / "t9/README.md"))
    )
    parent = Path(
        os.environ.get(
            "RAIL_RAW_ROOT", str(Path.home() / "t9/<user>/data/RAILWAY/b-evpub/tests")
        )
    )
    assert marker.is_file()
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=parent) as root:
        yield Storage(root, db, mount_marker=marker)


class Inputs:
    def __init__(self, db, store):
        self.db, self.store = db, store
        self.source = db.execute(
            "INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic input test','document') RETURNING id",
            (uuid4().hex,),
        ).fetchone()[0]
        self.processor = "evpub.fixture_" + uuid4().hex + "@1"
        db.execute(
            """INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
        VALUES (%s,'doc_writer','doc','fixture','scheduled',1,'{}',60,10,'fixture','{}','{}','none',1,'none','{}','fixture:parse','tests/engine/EI')""",
            (self.processor,),
        )
        self.data = self.put(b"Synthetic railway document " + str(self.source).encode())
        dataset = db.execute(
            "INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES (%s,'fixture','1','Synthetic','documents') RETURNING id",
            (self.source,),
        ).fetchone()[0]
        fetch = db.execute(
            """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at)
        VALUES (%s,'fixture','https://example.invalid/fixture','{}','manual','http','new_bytes',%s,'2026-01-01') RETURNING id""",
            (self.source, self.data),
        ).fetchone()[0]
        self.edition = db.execute(
            "SELECT core.register_edition(%s)",
            (
                Jsonb(
                    dict(
                        dataset_id=str(dataset),
                        edition_key=self.data,
                        first_fetch_id=str(fetch),
                        captured_basis="captured",
                        completeness="partial",
                        scope={},
                    )
                ),
            ),
        ).fetchone()[0]

    def put(self, data):
        return self.store.put(
            io.BytesIO(data),
            dict(
                source_id=str(self.source),
                artifact_class="document_original",
                durability="original",
                retention_class="original",
                media_type="application/octet-stream",
                run_id=None,
                source_artifact_sha=None,
            ),
        )["sha256"]

    def body(self, **settings):
        return dict(
            version=1,
            inputs=[
                dict(
                    sha256=self.data, role="data", version="fixture/1", member_path=None
                )
            ],
            parent_manifests=[],
            recipe=dict(
                processor_key=self.processor,
                processor_version="1",
                code_sha256=hashlib.sha256(b"fixture code/1").hexdigest(),
                models=[],
                pages=[],
                settings=settings,
            ),
        )

    def register(self, body=None):
        from railway_engine.storage.manifests import ManifestStore

        return ManifestStore(self.db, self.store).put(
            "input_manifest", body or self.body(), source_id=self.source, run_id=None
        )

    def reading(self, manifest):
        from railway_engine.documents.publication.lineage import config_digest

        return self.db.execute(
            "SELECT core.start_reading(%s,%s,%s,%s)",
            (self.edition, self.processor, "1", config_digest("0" * 64, manifest)),
        ).fetchone()[0]


@pytest.fixture
def inputs(db, store):
    return Inputs(db, store)
