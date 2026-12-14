"""Small synthetic revisions and Unicode documents; retained K statistics stay labelled."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from railway_engine.db.serving import ServingStore
from railway_engine.db.time import CanonicalWriter
from railway_engine.storage import Storage

TEXT = "🚆 Railway audit: Cafe\u0301 costs are preserved exactly. No normalization."


def context(db, conversation_id=None):
    now = (
        db.execute("SELECT clock_timestamp()")
        .fetchone()[0]
        .isoformat()
        .replace("+00:00", "Z")
    )
    c = dict(
        workspace_id=str(
            db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]
        ),
        user_id=str(
            db.execute(
                "SELECT id FROM app.user_account WHERE display_name='Project owner'"
            ).fetchone()[0]
        ),
        conversation_id=conversation_id,
        agent_run_id=None,
        task_id=None,
        turn_id=None,
        tool_call_id=None,
        idempotency_key=str(uuid4()),
        origin="chat",
        base_version=None,
        task=None,
        source_asof=now,
        system_asof=now,
    )
    store = ServingStore(db)
    if not conversation_id:
        c["conversation_id"] = str(
            store.create_conversation(c, "TF synthetic scenario")
        )
    c["task_id"] = c["turn_id"] = str(uuid4())
    message = store.append_user_message(
        c, dict(role="user", parts=[], client_request_id=str(uuid4()))
    )
    c["agent_run_id"] = store.start_run(
        c,
        dict(
            trigger_message_id=message["id"],
            client_request_id=str(uuid4()),
            model_profile="synthetic",
            prompt_profile="evidence",
            budget_profile="standard",
            prompt_manifest_version="1",
            runtime_version="TF-test",
        ),
    )["id"]
    return next_call(db, c, "snapshot", 1)


def next_call(db, c, name, seq):
    c = c | {"tool_call_id": None, "idempotency_key": str(uuid4())}
    call = ServingStore(db).record_tool_call(
        c,
        dict(
            seq=seq,
            attempt_no=1,
            mcp_server="rail-workspace"
            if name
            in ("render_widget", "step_rescale", "step_append", "widget_annotate")
            else "rail-evidence",
            tool_name=name,
            contract_version="1",
            args={},
            allowed=True,
            status="ok",
        ),
    )
    return c | {"tool_call_id": call["id"]}


def publish_document(db, root, text=TEXT):
    assert (Path.home() / "railway-data/README.md").is_file()
    from railway_engine.data_root import data_root
    root = data_root() / "fixtures/TF" / db.info.dbname
    root.mkdir(parents=True, exist_ok=True)
    marker = root / "README.md"
    marker.write_text("Explicitly synthetic TF document fixture.\n")
    raw = root / "raw"
    raw.mkdir(exist_ok=True)
    source = db.execute(
        "INSERT INTO raw.source(source_key,publisher_label,kind) VALUES(%s,'Synthetic TF','document') RETURNING id",
        ("tf-" + uuid4().hex,),
    ).fetchone()[0]
    artifact = Storage(raw, db, mount_marker=marker).put(
        BytesIO(text.encode()),
        dict(
            source_id=str(source),
            artifact_class="document_original",
            durability="original",
            retention_class="original",
            run_id=None,
            media_type="text/plain",
        ),
    )
    fetch = db.execute(
        """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
        VALUES(%s,'unicode','https://example.invalid/tf-synthetic','{}','manual','http','new_bytes',%s) RETURNING id""",
        (source, artifact["sha256"]),
    ).fetchone()[0]
    dataset = db.execute(
        """INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain)
        VALUES(%s,'TF','1','Synthetic Unicode audit','documents') RETURNING id""",
        (source,),
    ).fetchone()[0]
    processor = "tf.fixture_" + uuid4().hex + "@1"
    db.execute(
        """INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,
        timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
        VALUES(%s,'doc_writer','cpu','fixture','scheduled',1,'{}',60,10,'fixture','{}','{}','none',1,'none','{}','fixture:parse','tests/engine/TF')""",
        (processor,),
    )
    writer = CanonicalWriter(db)
    edition = writer.register_edition(
        dict(
            dataset_id=str(dataset),
            edition_key=artifact["sha256"],
            first_fetch_id=str(fetch),
            captured_basis="captured",
            completeness="partial",
            scope={},
        )
    )
    from railway_engine.documents.publication.lineage import (
        register_capture_inputs,
        config_digest,
    )

    storage = Storage(raw, db, mount_marker=marker)
    input_sha = register_capture_inputs(
        db,
        storage,
        source_id=source,
        sha=artifact["sha256"],
        processor_key=processor,
        processor_version="1",
        settings={"fixture": "TF-unicode", "source_id": str(source)},
        code_path=__file__,
    )
    reading = writer.start_reading(
        edition, processor, "1", config_digest("0" * 64, input_sha)
    )
    document, passage, evidence = (str(uuid4()) for _ in range(3))
    rows = dict(
        input_manifest_sha=input_sha,
        evidence=[
            dict(
                id=evidence,
                artifact_sha=artifact["sha256"],
                selector_type="text_span",
                selector=dict(
                    selector_type="text_span",
                    char_start=0,
                    char_end=len(text),
                    text_sha=sha256(text.encode()).hexdigest(),
                    quote=text,
                ),
                selector_digest=sha256(text.encode()).hexdigest(),
                retention="original_bytes",
                display="full",
                strength="native_verified",
            )
        ],
        documents=[
            dict(
                id=document,
                edition_id=str(edition),
                artifact_sha=artifact["sha256"],
                doc_type="audit_report",
                title="Synthetic Unicode audit",
                issuer_label="Synthetic TF",
                languages=["en"],
                retention="original_bytes",
                display="full",
            )
        ],
        parse_runs=[dict(pipeline_version="TF-synthetic/1", status="text_ready")],
        passages=[
            dict(
                id=passage,
                document_id=document,
                ordinal=0,
                kind="paragraph",
                text=text,
                text_unaccented=text,
                language="en",
                strength="native_verified",
                retention="original_bytes",
                display="full",
                evidence_id=evidence,
            )
        ],
    )
    writer.publish_reading(reading, rows)
    from railway_engine.documents.publication.families import publish_rows

    publish_rows(
        db,
        storage,
        document,
        reading,
        input_sha,
        rows,
        dict(families=["passages", "tables"], pages=None, expected_manifest_sha=None),
    )
    import os

    os.environ["RAIL_RAW_ROOT"] = str(raw)
    return dict(
        reading_id=str(reading),
        passage_id=passage,
        document_id=document,
        evidence_id=evidence,
        text=text,
    )


class FixedEmbedder:
    model, revision, dimension = "TF-synthetic", "1", 1024

    def encode(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts]
