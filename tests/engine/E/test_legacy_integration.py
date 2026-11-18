"""Linux R/T acceptance for owned native and synthetic PDF representation pairs."""
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from railway_engine.documents.legacy.preparation import prepare_legacy,replay_legacy,transcription_view
from railway_engine.documents.legacy.publication import LegacyPublisher
from .test_legacy_preparation import control,structure_only


def fixture_storage(parent, connection):
    from railway_engine.storage import Storage
    marker=parent/"synthetic-drive/README.md"
    marker.parent.mkdir(parents=True)
    marker.write_text("SYNTHETIC TEST STORE ONLY; no production source.\n")
    raw_root=marker.parent/"raw"
    raw_root.mkdir()
    return Storage(raw_root,connection,mount_marker=marker)


@pytest.fixture(scope="module")
def database():
    from infra.containers.test_support import migrated_test_database
    from railway_engine.documents.parse.jobs import register_processors
    from railway_engine.jobs import Jobs
    with migrated_test_database(None,"postgresql://postgres@db:5432/postgres") as url:
        register_processors(Jobs(url,backend="thin-ledger"))
        from railway_engine.documents.legacy.jobs import register_processors as register_legacy
        register_legacy(Jobs(url,backend="thin-ledger"))
        yield url


@pytest.mark.parametrize("extension",["doc","xls","ppt","pdf1","pdf2"])
def test_legacy_canonical_publication_rollback_retry_and_original_edition(database,tmp_path,monkeypatch,extension):
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.documents.publication.lineage import parse_inputs
    from railway_engine.storage import Storage
    is_pdf=extension.startswith("pdf")
    if is_pdf:
        from .legacy_pdf_controls import control as pdf_control,v2_control
        raw,conversion,handoff=(v2_control if extension=="pdf2" else pdf_control)()
    else:raw,conversion,handoff=control(extension)
    monkeypatch.setenv("RAIL_LEGACY_FORMATS_ENABLED","1")
    with psycopg.connect(database) as db:
        source=db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic legacy conformance','document') RETURNING id",(uuid4().hex,)).fetchone()[0]
        workspace=db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]
        handoff["context"]["workspace_id"]=str(workspace)
        run=db.execute("INSERT INTO ops.run(processor_key,workspace_id,trigger,requested_by_kind,lane,queue_key,priority,idempotency_key,payload,max_attempts) VALUES ('doc.parse@1',%s,'manual','system','doc','legacy-fixture',50,%s,'{}',2) RETURNING id",(workspace,uuid4().hex)).fetchone()[0]
        storage=fixture_storage(tmp_path,db)
        storage.put(BytesIO(raw),dict(source_id=str(source),artifact_class="document_original",durability="original",
            retention_class="original",run_id=str(run),media_type=handoff["media_type"]))
        rights=db.execute("INSERT INTO acq.rights_check(host,url,rights_case,retention,display) VALUES ('example.invalid',%s,%s,%s,%s) RETURNING id",tuple(handoff[k] for k in ("source_url","rights_case","retention","display"))).fetchone()[0]
        fetch=db.execute("INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at,rights_check_id) VALUES (%s,%s,%s,'{}','manual','local_import','new_bytes',%s,%s,%s) RETURNING id",
            (source,uuid4().hex,handoff["source_url"],handoff["artifact_sha256"],handoff["captured_at"],rights)).fetchone()[0]
        dataset=db.execute("INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES (%s,'fixture','1','Legacy conformance','documents') RETURNING id",(source,)).fetchone()[0]
        edition=CanonicalWriter(db).register_edition(dict(dataset_id=str(dataset),edition_key=handoff["artifact_sha256"],
            first_fetch_id=str(fetch),captured_basis="captured",completeness="partial",scope={}))
        if is_pdf:
            from railway_engine.documents.legacy.service import LegacyParser
            from railway_engine.documents.legacy.pdf_fallback import replay_pdf_fallback,transcription_view as pdf_view
            from railway_engine.documents.legacy.pdf_publication import PDFPublisher
            parser=LegacyParser(storage,handoff,conversion,run_id=str(run),accepted_images={conversion.receipt["image_digest"]})
            hints=dict(media_type=handoff["media_type"],language_hint=handoff["language_hint"],doc_type_hint=handoff["doc_type_hint"],page_range=None)
            policy=dict(mode="batch",max_rung="R1",vision_token_budget=0,deadline_s=60)
            parser.parse_structure(handoff["artifact_sha256"],hints,policy)
            prepared=parser.prepared
        else:
            prepared=prepare_legacy(raw,handoff,conversion,str(run),accepted_images={conversion.receipt["image_digest"]},reader=structure_only)
        model=prepared.model
        cells=[c for t in model["tables"] for c in t["cells"]]
        normalized=dict(tables=deepcopy(model["tables"]),cells=deepcopy(cells),evidence_selectors=[],
            checks=[check for t in model["tables"] for check in t["checks"]],
            counts=dict(tables=len(model["tables"]),cells=len(cells),flags=sum(len(c["flags"]) for c in cells)))
        images=dict(artifact_sha=handoff["artifact_sha256"],renderer_version="unpaginated/1",pages=[])
        context=dict(edition_id=str(edition),processor_key="doc.parse@1",processor_version="1",config_digest="f"*64,
                     role="primary",context=handoff["context"])
        body=parse_inputs(model,images,context,settings={},code_path=__file__)
        update=dict(families=["passages","tables"],pages=None,expected_manifest_sha=None)
        publisher=(PDFPublisher if is_pdf else LegacyPublisher)(db,storage,prepared,raw,conversion.converted)
        def publish():
            return publisher.publish_document(model,images,normalized,context,input_manifest=body,family_update=update)
        with pytest.raises(RuntimeError,match="killed before commit"),db.transaction():
            assert publish()["status"]=="text_ready"
            raise RuntimeError("killed before commit")
        assert db.execute("SELECT count(*) FROM doc.document").fetchone()[0]==0
        result=publish()
        assert result["status"]=="text_ready"
        assert db.execute("SELECT artifact_sha FROM doc.document").fetchone()[0]==handoff["artifact_sha256"]
        assert db.execute("SELECT count(*) FROM raw.fetch").fetchone()[0]==1
        assert db.execute("SELECT count(*) FROM doc.page").fetchone()[0]==0
        assert db.execute("SELECT count(*) FROM doc.table_cell").fetchone()[0]==0
        rows=db.execute("SELECT p.text,p.strength,e.artifact_sha,e.selector,e.original_locator FROM doc.passage p JOIN raw.evidence e ON e.id=p.evidence_id ORDER BY p.ordinal").fetchall()
        replay=replay_pdf_fallback if is_pdf else replay_legacy
        assert [r[0] for r in rows]==replay(raw,conversion.converted,prepared)
        view=(pdf_view if is_pdf else transcription_view)(prepared)
        for text,strength,sha,selector,location in rows:
            assert strength=="text_layer_unchecked" and sha==handoff["artifact_sha256"]
            assert selector["selector_type"]=="text_span" and view[selector["char_start"]:selector["char_end"]]==text
            assert location["legacy"]["converted_artifact_sha"]==conversion.receipt["converted_sha256"]
            if is_pdf:assert location["legacy"]["pdf"]["converted_page"]>=1
        before=db.execute("SELECT (SELECT count(*) FROM core.reading),(SELECT count(*) FROM raw.artifact),(SELECT count(*) FROM raw.evidence)").fetchone()
        assert publish()==result
        assert before==db.execute("SELECT (SELECT count(*) FROM core.reading),(SELECT count(*) FROM raw.artifact),(SELECT count(*) FROM raw.evidence)").fetchone()
        manifest=db.execute("SELECT m.body FROM core.reading r JOIN raw.manifest m ON m.sha256=r.input_manifest_sha WHERE r.id=%s",(result["parse_run_id"],)).fetchone()[0]
        assert len([entry for entry in manifest["inputs"] if entry["role"]=="attachment"])==(6 if extension=="pdf2" else 5)
        assert db.execute("SELECT source_artifact_sha,retention_class FROM raw.artifact WHERE sha256=%s",(conversion.receipt["converted_sha256"],)).fetchone()==(handoff["artifact_sha256"],"unique_derived")
        if extension=="pdf2":
            assert db.execute("SELECT source_artifact_sha,retention_class FROM raw.artifact WHERE sha256=%s",(conversion.receipt["native_failure"]["artifact_sha256"],)).fetchone()==(handoff["artifact_sha256"],"unique_derived")
        db.rollback()
