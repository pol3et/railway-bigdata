"""Pending Linux acceptance: retained intake -> actual reader -> J/T publication."""
from dataclasses import asdict
from io import BytesIO
import json
from uuid import uuid4

import pytest

from .test_legacy_preparation import control


@pytest.mark.parametrize("representation,on_request,interrupted",[
    ("native",False,False),("native",True,False),("native",False,True),
    ("pdf1",False,True),("pdf2",True,True)])
def test_retained_legacy_job_has_atomic_completion_and_exact_retry(database,db,raw_root,tmp_path,monkeypatch,representation,on_request,interrupted):
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.documents.legacy.intake import queue_retained
    from railway_engine.documents.legacy.jobs import register_processors,parse_job
    from railway_engine.documents.news.jobs import register_processors as register_claims
    from railway_engine.documents.search.jobs import register_processors as register_search
    from railway_engine.jobs import Jobs,JobContext
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.storage import Storage

    if representation=="native":raw,conversion,handoff=control("doc")
    else:
        from .legacy_pdf_controls import control as pdf_control,v2_control
        raw,conversion,handoff=(v2_control if representation=="pdf2" else pdf_control)()
    monkeypatch.setenv("RAIL_LEGACY_FORMATS_ENABLED","1")
    jobs=Jobs(database,backend="thin-ledger")
    register_processors(jobs);register_search(jobs);register_claims(jobs)
    source=db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic retained legacy job','document') RETURNING id",(uuid4().hex,)).fetchone()[0]
    workspace=db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]
    context=JobContext(workspace,uuid4())
    handoff["context"]={key:str(value) if value is not None else None for key,value in asdict(context).items()}
    if on_request:handoff.update(trigger="on_request",priority_class="interactive")
    storage=Storage(raw_root,db)
    storage.put(BytesIO(raw),dict(source_id=str(source),artifact_class="document_original",durability="original",
        retention_class="original",run_id=None,media_type=handoff["media_type"]))
    rights=db.execute("INSERT INTO acq.rights_check(host,url,rights_case,retention,display) VALUES ('example.invalid',%s,%s,%s,%s) RETURNING id",tuple(handoff[k] for k in ("source_url","rights_case","retention","display"))).fetchone()[0]
    fetch=db.execute("INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at,rights_check_id) VALUES (%s,%s,%s,'{}','manual','local_import','new_bytes',%s,%s,%s) RETURNING id",
        (source,uuid4().hex,handoff["source_url"],handoff["artifact_sha256"],handoff["captured_at"],rights)).fetchone()[0]
    writer=CanonicalWriter(db)
    dataset=writer.create_dataset(dict(source_id=str(source),publisher_code="fixture",release_lineage="1",title="Synthetic retained legacy",domain="documents"))
    writer.register_edition(dict(dataset_id=str(dataset),edition_key=handoff["artifact_sha256"],first_fetch_id=str(fetch),captured_basis="captured",completeness="partial",scope={}))
    db.commit()
    config=dict(policy=dict(mode="batch",max_rung="R1",vision_token_budget=0,deadline_s=60),
        embedding=dict(embedding_model="BAAI/bge-m3",model_revision="fixture/1",keyword_engine="builtin"),
        claims=dict(model="unqualified",prompt_version="claims/1"),output_dir=None,
        approved_images=[conversion.receipt["image_digest"]])
    path=tmp_path/"legacy.json";path.write_text(json.dumps(config))
    monkeypatch.setenv("RAIL_LEGACY_PARSE_CONFIG",str(path))
    monkeypatch.setenv("RAIL_RAW_ROOT",str(raw_root))
    from psycopg.conninfo import make_conninfo
    monkeypatch.setenv("RAIL_ADMIN_RO_DATABASE_URL",make_conninfo(database,user="admin_ro"))
    monkeypatch.setenv("RAIL_DATABASE_URL",make_conninfo(database,user="doc_writer"))
    def submit():
        with jobs.connection() as connection,connection.transaction():
            return queue_retained(jobs,Storage(raw_root,connection),handoff,raw,conversion,config,connection=connection)
    queued=submit()
    claim=jobs.claim("legacy-test",lanes=["doc"],queue_keys=["documents-express" if on_request else "documents"])
    assert claim and claim.run["id"]==queued["run_id"]
    payload=claim.run["payload"]
    if interrupted:
        complete=jobs.complete
        def killed(*args,**kwargs):raise RuntimeError("synthetic interruption before job completion")
        monkeypatch.setattr(jobs,"complete",killed)
        with pytest.raises(RuntimeError,match="synthetic interruption"):
            parse_job(HandlerContext(jobs,claim),payload)
        assert db.execute("SELECT count(*) FROM doc.document").fetchone()[0]==0
        assert db.execute("SELECT count(*) FROM core.reading").fetchone()[0]==0
        monkeypatch.setattr(jobs,"complete",complete)
    result=parse_job(HandlerContext(jobs,claim),payload)
    assert result["status"]=="text_ready" and result["page_status"]==[]
    assert db.execute("SELECT count(*) FROM raw.fetch").fetchone()[0]==1
    assert db.execute("SELECT count(*) FROM doc.page").fetchone()[0]==0
    assert db.execute("SELECT count(*) FROM doc.table_cell").fetchone()[0]==0
    assert db.execute("SELECT count(*) FROM ops.model_call").fetchone()[0]==0
    assert db.execute("SELECT count(*) FROM doc.passage WHERE strength<>'text_layer_unchecked'").fetchone()[0]==0
    assert db.execute("SELECT count(*) FROM raw.evidence WHERE artifact_sha<>%s",(handoff["artifact_sha256"],)).fetchone()[0]==0
    if representation.startswith("pdf"):
        assert db.execute("SELECT DISTINCT pipeline_version FROM doc.parse_run").fetchall()==[("document-legacy-pdf/1",)]
        locations=db.execute("SELECT original_locator FROM raw.evidence").fetchall()
        assert locations and all(row[0]["legacy"]["pdf"]["converted_page"]>=1 for row in locations)
        if representation=="pdf2":
            native_sha=conversion.receipt["native_failure"]["artifact_sha256"]
            assert db.execute("SELECT source_artifact_sha,retention_class FROM raw.artifact WHERE sha256=%s",(native_sha,)).fetchone()==(handoff["artifact_sha256"],"unique_derived")
    assert db.execute("SELECT count(*) FROM ops.run WHERE parent_run_id=%s AND processor_key='doc.embed@1'",(queued["run_id"],)).fetchone()[0]==1
    assert jobs.wait(queued["run_id"],0,context=context)["status"]=="succeeded"
    before=db.execute("SELECT (SELECT count(*) FROM core.reading),(SELECT count(*) FROM doc.passage),(SELECT count(*) FROM raw.artifact)").fetchone()
    assert submit()["duplicate_of"]==queued["run_id"]
    assert db.execute("SELECT (SELECT count(*) FROM core.reading),(SELECT count(*) FROM doc.passage),(SELECT count(*) FROM raw.artifact)").fetchone()==before
