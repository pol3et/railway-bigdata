import io
from dataclasses import replace
from uuid import uuid4

from psycopg.types.json import Jsonb


def link(db, source):
    return db.execute(
        "INSERT INTO acq.link_ref(url,host,origin,locator) VALUES ('https://public.example/report.pdf','public.example','registry_candidate',%s) RETURNING link_id",
        (Jsonb({"source_id": source}),),
    ).fetchone()[0]


def service(jobs):
    from railway_engine.acquisition.requests import FetchService

    return FetchService(
        jobs, runner_verified=True, resolver=lambda h, p: ["93.184.216.34"]
    )


def test_unknown_link_refused(jobs, context):
    s = service(jobs)
    for value in [str(uuid4()), "https://public.example/injected", "../secret"]:
        result = s.request_fetch(value, "read_page", context=context)
        assert (
            result["status"] == "refused"
            and result["refusal_code"] == "NOT_A_KNOWN_REFERENCE"
        )
    with jobs.connection() as db:
        assert db.execute("SELECT count(*) AS n FROM ops.run").fetchone()["n"] == 0


def test_fetch_ready_after_text_ready(db, jobs, context, source, store, metadata):
    s = service(jobs)
    held = link(db, source)
    accepted = s.request_fetch(str(held), "store_document", context=context)
    assert accepted["status"] == "accepted"
    assert s.fetch_status(accepted["request_id"], context=context)["status"] == "queued"
    claim = jobs.claim("r-test", lanes=["net"], queue_keys=["net"])
    assert (
        claim is not None
        and claim.run["priority"] == 100
        and claim.run["trigger"] == "on_request"
    )
    assert (
        s.fetch_status(accepted["request_id"], context=context)["status"] == "fetching"
    )
    artifact = store.put(
        io.BytesIO(b"%PDF request"),
        dict(
            metadata,
            artifact_class="document_original",
            retention_class="original",
            durability="original",
        ),
    )
    result = {
        "kind": "new_bytes",
        "artifact_sha": artifact["sha256"],
        "byte_count": 12,
        "http_status": 200,
        "headers_subset": {},
        "injection_suspect": False,
        "handoff": None,
    }
    jobs.complete(claim, result)
    assert s.fetch_status(accepted["request_id"], context=context)["status"] == "stored"
    dataset = db.execute(
        "INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES (%s,'r','r','Synthetic','documents') RETURNING id",
        (source,),
    ).fetchone()[0]
    edition = db.execute(
        "INSERT INTO core.edition(dataset_id,edition_key,captured_basis,scope,completeness,captured_at) VALUES (%s,'r','captured','{}','unknown',now()) RETURNING id",
        (dataset,),
    ).fetchone()[0]
    doc = db.execute(
        "INSERT INTO doc.document(edition_id,artifact_sha,doc_type) VALUES (%s,%s,'report') RETURNING id",
        (edition, artifact["sha256"]),
    ).fetchone()[0]
    # A parse row alone is insufficient: no published primary reading yet.
    reading = db.execute(
        "INSERT INTO core.reading(edition_id,processor_key,processor_version,config_digest,role,status,reason) VALUES (%s,'acq.fetch@1','test',%s,'primary','running','initial') RETURNING id",
        (edition, "a" * 64),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO doc.parse_run(reading_id,pipeline_version,status) VALUES (%s,'test','text_ready')",
        (reading,),
    )
    assert (
        s.fetch_status(accepted["request_id"], context=context)["status"] == "parsing"
    )
    reading = db.execute(
        "INSERT INTO core.reading(edition_id,processor_key,processor_version,config_digest,role,status,reason,published_at) VALUES (%s,'acq.fetch@1','test',%s,'primary','published','initial',now()) RETURNING id",
        (edition, "b" * 64),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO doc.parse_run(reading_id,pipeline_version,status,instruction_like_text) VALUES (%s,'test','text_ready',true)",
        (reading,),
    )
    # Legacy publication metadata from zero-text-ready.json cannot prove text.
    empty = s.fetch_status(accepted['request_id'], context=context)
    assert empty['status'] != 'ready'
    assert empty['error_code'] == 'NO_READABLE_TEXT'
    _passage(db, reading, doc, artifact['sha256'], text=' \t\n')
    assert s.fetch_status(accepted['request_id'], context=context)['status'] != 'ready'
    _passage(db, reading, doc, artifact['sha256'])
    ready = s.fetch_status(accepted["request_id"], context=context)
    assert ready["status"] == "ready" and ready["document_id"] == str(doc)
    assert ready["injection_suspect"] is True
    assert not any(k in ready for k in ("text", "page_text", "quote"))
    duplicate = s.request_fetch(
        str(held), "store_document", context=replace(context, request_id=uuid4())
    )
    assert duplicate["status"] == "duplicate" and duplicate[
        "existing_document_id"
    ] == str(doc)


    newer = db.execute("INSERT INTO core.reading(edition_id,processor_key,processor_version,config_digest,role,status,reason,published_at) VALUES (%s,'acq.fetch@1','test',%s,'primary','published','initial',clock_timestamp()) RETURNING id", (edition, 'c'*64)).fetchone()[0]
    db.execute("INSERT INTO doc.parse_run(reading_id,pipeline_version,status) VALUES (%s,'test','text_ready')", (newer,))
    stale = s.fetch_status(accepted['request_id'], context=context)
    assert stale['status'] != 'ready' and stale['error_code'] == 'NO_READABLE_TEXT'


def test_fetch_scope_quota_and_agent_gate(db, jobs, context, source):
    from railway_engine.acquisition.requests import FetchService

    s = service(jobs)
    held = link(db, source)
    assert (
        FetchService(jobs).request_fetch(str(held), "read_page", context=context)[
            "refusal_code"
        ]
        == "RUNNER_NOT_VERIFIED"
    )
    assert (
        s.request_fetch(str(held), "read_page", context=context, requested_by="agent")[
            "refusal_code"
        ]
        == "AGENT_FETCH_DEFERRED"
    )
    accepted = s.request_fetch(str(held), "read_page", context=context)
    foreign = db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[
        0
    ]
    assert (
        s.fetch_status(
            accepted["request_id"], context=replace(context, workspace_id=foreign)
        )["error_code"]
        == "NOT_FOUND"
    )
    # Guard counts are read from immutable requests, independently of run status.
    db.execute(
        "INSERT INTO acq.fetch_request(request_id,link_id,workspace_id,requested_by_kind,refusal_code) SELECT uuidv7(),%s,%s,'user','SYNTHETIC' FROM generate_series(1,100)",
        (held, context.workspace_id),
    )
    other = link(db, source)
    assert (
        s.request_fetch(
            str(other), "read_page", context=replace(context, request_id=uuid4())
        )["refusal_code"]
        == "QUOTA_EXCEEDED"
    )


def test_known_refusal_audited_and_page_hint_forwarded(db, jobs, context, source):
    from railway_engine.acquisition.requests import FetchService

    held = link(db, source)
    blocked = FetchService(
        jobs, runner_verified=True, resolver=lambda h, p: ["127.0.0.1"]
    )
    refused = blocked.request_fetch(str(held), "read_page", context=context)
    assert refused["status"] == "refused" and refused["request_id"] == str(
        context.request_id
    )
    row = db.execute(
        "SELECT refusal_code,root_run_id FROM acq.fetch_request WHERE request_id=%s",
        (context.request_id,),
    ).fetchone()
    assert row == ("PRIVATE_ADDRESS", None)
    other = link(db, source)
    new = replace(context, request_id=uuid4())
    accepted = service(jobs).request_fetch(
        str(other), "read_page", page_hint=3, context=new
    )
    payload = db.execute(
        "SELECT payload FROM ops.run WHERE id=%s", (accepted["root_run_id"],)
    ).fetchone()[0]
    assert payload["pages"] == [3]


def _passage(db, reading, document, sha, text="Readable synthetic text"):
    evidence = db.execute("INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,strength,retention,display) VALUES (%s,'pdf_region','{}',%s,'native_verified','original_bytes','excerpt') RETURNING id", (sha, uuid4().hex*2)).fetchone()[0]
    db.execute("INSERT INTO doc.page(reading_id,page_no,width_pt,height_pt,status) VALUES (%s,1,600,800,'accepted') ON CONFLICT DO NOTHING", (reading,))
    ordinal = db.execute('SELECT count(*) FROM doc.passage WHERE reading_id=%s', (reading,)).fetchone()[0]
    db.execute("INSERT INTO doc.passage(reading_id,document_id,ordinal,kind,text,page_no,strength,evidence_id) VALUES (%s,%s,%s,'paragraph',%s,1,'native_verified',%s)", (reading, document, ordinal, text, evidence))
