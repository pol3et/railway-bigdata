"""Synthetic review data only; never evidence of a real completed project task."""

from uuid import uuid4
from psycopg.types.json import Jsonb
import hashlib
import json
from db.tests.H.test_review import returned
from railway_engine.review import Review
from railway_engine.db.time import CanonicalWriter
from tests.engine.TF.fixtures import (
    publish_document,
    context as context,
    next_call as next_call,
)


def project_fixture(db, root):
    pair = publish_pair(db)
    project = pair["payload"]["data"]["subject_id"]
    contract = pair["payload"]["data"]["object_id"]
    evidence = pair["payload"]["data"]["evidence_ids"][0]
    doc = publish_document(
        db,
        root,
        text="🚆 Synthetic project costs increased from EUR 10 to EUR 12, according to the audit. Fixture "
        + uuid4().hex,
    )
    edition, processor = db.execute(
        "SELECT edition_id,processor_key FROM core.reading WHERE id=%s",
        (doc["reading_id"],),
    ).fetchone()
    writer = FixtureWriter(db)
    claim = str(uuid4())
    processor = clone_processor(db, processor)
    reading = writer.start_reading(edition, processor, "2", "1" * 64)
    writer.publish_reading(
        reading,
        {
            "records": [
                dict(
                    id=claim,
                    kind="claim",
                    lineage_key=claim,
                    evidence_id=doc["evidence_id"],
                    data=dict(
                        passage_id=doc["passage_id"],
                        modality="assertion",
                        polarity="positive",
                        quote_exact=doc["text"],
                        quote_prefix="",
                        quote_suffix="",
                        quote_verified=True,
                    ),
                )
            ]
        },
    )
    # Name and individual reported contribution, preserving the source grain.
    edition, processor = db.execute(
        "SELECT edition_id,processor_key FROM core.reading WHERE id=(SELECT reading_id FROM core.record WHERE id=%s)",
        (project,),
    ).fetchone()
    processor = clone_processor(db, processor)
    reading = writer.start_reading(edition, processor, "2", "2" * 64)
    from railway_engine.acquisition.projects.portfolio import money

    amount = str(uuid4())
    project_name = "Synthetic Railway " + uuid4().hex
    rows = [
        dict(
            id=str(uuid4()),
            kind="entity_name",
            lineage_key=uuid4().hex,
            evidence_id=evidence,
            data=dict(
                entity_id=project,
                name=project_name,
                name_kind="source_label",
                language="en",
            ),
        ),
        dict(
            id=amount,
            kind="money_flow",
            lineage_key=amount,
            evidence_id=evidence,
            data=money(
                "12.30",
                context=contract,
                grain="project",
                field="euContribution",
                currency="EUR",
                currency_source="published",
                kind="contribution_reported",
            ),
        ),
    ]
    writer.publish_reading(reading, {"records": rows})
    owner = str(
        db.execute(
            "SELECT id FROM app.user_account WHERE platform_role='admin'"
        ).fetchone()[0]
    )
    reviewer = str(
        db.execute(
            "SELECT id FROM app.user_account WHERE platform_role='reviewer'"
        ).fetchone()[0]
    )
    workspace = str(
        db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]
    )
    spec = dict(
        project_id=project,
        assignee=reviewer,
        relations=[
            dict(
                subject_id=claim,
                predicate="about",
                object_id=project,
                evidence_ids=[doc["evidence_id"]],
            ),
            dict(
                subject_id=contract,
                predicate="funds",
                object_id=project,
                evidence_ids=[evidence],
            ),
        ],
    )
    return dict(
        project=project,
        name=project_name,
        claim=claim,
        contract=contract,
        amount=amount,
        doc=doc,
        spec=spec,
        review=Review(db, actor_id=owner, workspace_id=workspace),
        reviewer=reviewer,
    )


def accept_bundle(f, bundle, *, negative=False, revision=1):
    result = returned(bundle, revision=revision)
    template = result["sessions"][0]["labels"][0]
    result["sessions"][0]["labels"] = [
        template
        | dict(
            item_id=i["item_id"],
            label=("not_about" if negative else "about")
            if i["item_kind"] == "match.passage_about_project"
            else ("no" if negative else "yes"),
        )
        for i in bundle["items"]
    ]
    return f["review"].as_actor(f["reviewer"]).import_return(result)


def clone_processor(db, original):
    key = "ar.fixture_" + uuid4().hex + "@1"
    db.execute(
        "INSERT INTO ops.processor SELECT (jsonb_populate_record(NULL::ops.processor,to_jsonb(p)||jsonb_build_object('processor_key',%s::text))).* FROM ops.processor p WHERE processor_key=%s",
        (key, original),
    )
    return key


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
    from io import BytesIO

    sha = input_store(db).put(
        BytesIO(json.dumps({"synthetic": "Synthetic AR pair " + str(source)}).encode()),
        dict(
            source_id=str(source),
            artifact_class="publisher_response",
            durability="original",
            retention_class="original",
            run_id=None,
            media_type="text/plain",
        ),
    )["sha256"]
    fetch = db.execute(
        """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at)
        VALUES (%s,'synthetic','https://example.org/synthetic','{}','manual','http','new_bytes',%s,'2026-01-01') RETURNING id""",
        (source, sha),
    ).fetchone()[0]
    ev = db.execute(
        """INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
        VALUES (%s,'json_pointer','{"selector_type":"json_pointer","pointer":"/synthetic"}',%s,'original_bytes','full','native_verified') RETURNING id""",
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
        record(
            ids[0],
            "entity",
            {"entity_type": "project", "origin_source_id": str(source)},
        ),
        record(
            ids[1],
            "entity",
            {"entity_type": "contract", "origin_source_id": str(source)},
        ),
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
    writer = FixtureWriter(db)
    rid = writer.start_reading(edition, key, "1", "a" * 64)
    writer.publish_reading(rid, {"records": rows})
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


def input_store(db):
    """One real T9 store shared with TF's document fixture for this database."""
    from pathlib import Path
    import os
    from railway_engine.storage import Storage

    from railway_engine.data_root import data_root, default_marker
    root = data_root() / "fixtures/TF" / db.info.dbname / "raw"
    assert Path(default_marker()).is_file()
    root.mkdir(parents=True, exist_ok=True)
    os.environ["RAIL_RAW_ROOT"] = str(root)
    return Storage(root, db)


class FixtureWriter(CanonicalWriter):
    """Retain exact synthetic fixture rows; production publication is not mocked."""

    def publish_reading(self, reading, rows):
        if "input_manifest_sha" not in rows:
            from io import BytesIO
            from railway_engine.db.time import encode_payload
            from railway_engine.storage.manifests import ManifestStore, canonical_bytes
            from railway_engine.documents.publication.lineage import (
                input_manifest,
                input_entry,
            )

            db = self.connection
            edition, key, version, source, data = db.execute(
                "SELECT r.edition_id,r.processor_key,r.processor_version,d.source_id,f.artifact_sha FROM core.reading r "
                "LEFT JOIN core.edition e ON e.id=r.edition_id LEFT JOIN core.dataset d ON d.id=e.dataset_id "
                "LEFT JOIN raw.fetch f ON f.id=e.first_fetch_id WHERE r.id=%s",
                (reading,),
            ).fetchone()
            if source is None:
                endpoint = rows["records"][0]["data"]["object_id"]
                source = db.execute(
                    "SELECT d.source_id FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id JOIN core.edition e ON e.id=rd.edition_id JOIN core.dataset d ON d.id=e.dataset_id WHERE r.id=%s",
                    (endpoint,),
                ).fetchone()[0]
            store = input_store(db)
            sha = store.put(
                BytesIO(canonical_bytes(encode_payload(rows))),
                dict(
                    source_id=str(source),
                    artifact_class="upload",
                    durability="original",
                    retention_class="original",
                    run_id=None,
                    media_type="application/json",
                ),
            )["sha256"]
            entries = [input_entry(sha, "attachment", "sha256:" + sha)]
            if data:
                entries.append(input_entry(data, "data", "sha256:" + data))
            parents = sorted(
                {
                    str(x[0])
                    for row in rows.get("records", [])
                    if row["kind"] == "claim"
                    for x in db.execute(
                        "SELECT r.input_manifest_sha FROM doc.passage p JOIN core.reading r ON r.id=p.reading_id WHERE p.id=%s",
                        (row["data"]["passage_id"],),
                    )
                    if x[0]
                }
            )
            body = input_manifest(
                entries,
                processor_key=key,
                processor_version=version,
                code_path=__file__,
                settings={"fixture": "AR-explicit-rows"},
                pages=[],
                models=[],
                parents=parents,
            )
            pin = ManifestStore(db, store).put(
                "input_manifest", body, source_id=source, run_id=None
            )
            rows = rows | {"input_manifest_sha": pin}
        result = super().publish_reading(reading, rows)
        claims = [row for row in rows.get("records", []) if row["kind"] == "claim"]
        if claims:
            from railway_engine.documents.publication.families import publish_rows

            document, head = self.connection.execute(
                "SELECT d.id,d.generation_manifest_sha FROM doc.passage p JOIN doc.document d ON d.id=p.document_id WHERE p.id=%s",
                (claims[0]["data"]["passage_id"],),
            ).fetchone()
            publish_rows(
                self.connection,
                input_store(self.connection),
                document,
                reading,
                rows["input_manifest_sha"],
                rows,
                dict(families=["claims"], pages=None, expected_manifest_sha=head),
            )
        return result
