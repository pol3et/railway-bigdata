"""Retained conversion intake shares J's connection and preserves capture rights."""
from copy import deepcopy
from io import BytesIO
from uuid import uuid4

import pytest

from .test_legacy_preparation import control


def inputs():
    raw, conversion, handoff=control("doc")
    config=dict(policy=dict(mode="batch",max_rung="R1",vision_token_budget=0,deadline_s=120),
                embedding=dict(embedding_model="synthetic",model_revision="fixture/1",keyword_engine="builtin"),
                claims=dict(model="unqualified",prompt_version="claims-v1"),output_dir=None,
                approved_images=[conversion.receipt["image_digest"]])
    capture=dict(id=str(uuid4()),requested_uri=handoff["source_url"],
                 **{key:handoff[key] for key in ("retention","display","rights_case")})
    class Connection:
        def execute(self,query,args):return self
        def fetchall(self):return [capture]
    connection=Connection()
    writes=[]
    class Store:
        db=connection
        def _row(self,sha):return dict(source_id=str(uuid4()),byte_count=len(raw))
        def open(self,sha,options):return BytesIO(raw)
        def put(self,stream,metadata):
            from hashlib import sha256
            data=stream.read();writes.append((data,metadata))
            return dict(sha256=sha256(data).hexdigest())
    submitted=[]
    class Jobs:
        def submit(self,key,payload,priority,*,context,connection):
            assert connection is Store.db
            submitted.append((key,payload,priority,context))
            return dict(run_id=uuid4(),status="queued")
    return raw,conversion,handoff,config,capture,connection,Store(),Jobs(),writes,submitted


def test_intake_pins_conversion_receipt_and_original_capture_on_one_connection(monkeypatch):
    from railway_engine.documents.legacy.intake import queue_retained
    from railway_engine.documents.legacy.jobs import configuration_digest
    from railway_engine.documents.parse.publication import canonical_json
    from hashlib import sha256
    monkeypatch.setenv("RAIL_LEGACY_FORMATS_ENABLED","1")
    raw,conversion,handoff,config,capture,connection,store,jobs,writes,submitted=inputs()
    queue_retained(jobs,store,handoff,raw,conversion,config,connection=connection)
    assert len(writes)==2 and submitted[0][0]=="doc.legacy_parse@1"
    for data,metadata in writes:
        assert metadata["source_artifact_sha"]==handoff["artifact_sha256"]
        assert metadata["retention_class"]=="unique_derived"
    payload=submitted[0][1]
    assert payload["handoff"]==handoff and payload["converted_sha256"]==conversion.receipt["converted_sha256"]
    assert payload["receipt_sha256"]==sha256(canonical_json(conversion.receipt)).hexdigest()
    assert payload["config_digest"]==configuration_digest(config)


@pytest.mark.parametrize("case",["gate","rights","image","connection","original"])
def test_intake_refusal_precedes_retaining_or_queuing(case,monkeypatch):
    from railway_engine.documents.legacy.intake import queue_retained
    monkeypatch.setenv("RAIL_LEGACY_FORMATS_ENABLED","1")
    raw,conversion,handoff,config,capture,connection,store,jobs,writes,submitted=inputs()
    if case=="gate":monkeypatch.delenv("RAIL_LEGACY_FORMATS_ENABLED")
    elif case=="rights":capture["display"]="link_only"
    elif case=="image":config["approved_images"]=["sha256:"+"a"*64]
    elif case=="connection":connection=object()
    else:raw+=b"changed"
    with pytest.raises(ValueError,match="legacy_"):
        queue_retained(jobs,store,handoff,raw,conversion,config,connection=connection)
    assert writes==submitted==[]


def test_pdf_intake_retains_the_native_candidate_in_the_same_transaction(monkeypatch):
    from .legacy_pdf_controls import v2_control
    from railway_engine.documents.legacy.intake import queue_retained
    monkeypatch.setenv("RAIL_LEGACY_FORMATS_ENABLED","1")
    raw,previous,handoff,config,capture,connection,store,jobs,writes,submitted=inputs()
    original,conversion,pdf_handoff=v2_control()
    assert raw==original
    config["approved_images"]=[conversion.receipt["image_digest"]]
    queue_retained(jobs,store,handoff,raw,conversion,config,connection=connection)
    assert len(writes)==3 and any(data==conversion.native_attempt for data,metadata in writes)
    assert all(metadata["source_artifact_sha"]==handoff["artifact_sha256"] for data,metadata in writes)
    assert len(submitted)==1
