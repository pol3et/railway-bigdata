from .legacy_pdf_controls import _extract_pdf_text
"""Weak converted-PDF rows must satisfy the original-edition evidence guard."""
from uuid import uuid4
from copy import deepcopy
import pytest

from .legacy_pdf_controls import control


def test_pdf_rows_cite_original_weak_transcription_and_retained_pdf_anchors():
    from .legacy_pdf_controls import prepare_pdf_fallback,transcription_view
    from railway_engine.documents.legacy.pdf_publication import publication_rows,pdf_inputs
    from railway_engine.documents.news.preparation import parse_result
    from railway_engine.documents.parse.publication import canonical_json
    from railway_engine.documents.publication.lineage import parse_inputs
    from hashlib import sha256
    original,conversion,handoff=control()
    prepared=prepare_pdf_fallback(original,handoff,conversion,str(uuid4()),accepted_images={conversion.receipt["image_digest"]})
    model=prepared.model
    result=parse_result(model,sha256(canonical_json(model)).hexdigest(),0.0)
    context=dict(edition_id=str(uuid4()),processor_key="doc.legacy_parse@1",processor_version="1",config_digest="f"*64,role="primary",context=handoff["context"])
    rows=publication_rows(prepared,original,conversion.converted,context,result,doc_type="report",policy={},existing=None,lookup=lambda key:None,reader=_extract_pdf_text)
    assert rows["documents"][0]["artifact_sha"]==handoff["artifact_sha256"]
    assert rows["pages"]==rows["tables"]==rows["table_cells"]==[]
    view=transcription_view(prepared)
    evidence={row["id"]:row for row in rows["evidence"]}
    for passage in rows["passages"]:
        proof=evidence[passage["evidence_id"]]
        assert passage["page_no"] is None and passage["bbox"] is None
        assert passage["strength"]==proof["strength"]=="text_layer_unchecked"
        assert proof["artifact_sha"]==handoff["artifact_sha256"]
        selector=proof["selector"]
        assert selector["selector_type"]=="text_span"
        assert view[selector["char_start"]:selector["char_end"]]==passage["text"]
        assert proof["original_locator"]["legacy"]["pdf"]["converted_page"]>=1
    images=dict(artifact_sha=handoff["artifact_sha256"],renderer_version="unpaginated/1",pages=[])
    body=parse_inputs(model,images,context,settings={},code_path=__file__)
    enriched=pdf_inputs(body,prepared)
    assert len([entry for entry in enriched["inputs"] if entry["role"]=="attachment"])==5
    assert len(body["inputs"])==1
    assert enriched["recipe"]["settings"]["legacy_pdf"]["native_failure"]=="native_conversion_failed"


def pdf_request(version=1):
    from .legacy_pdf_controls import prepare_pdf_fallback,v2_control
    from railway_engine.documents.publication.lineage import parse_inputs
    from railway_engine.documents.legacy.pdf_publication import pdf_inputs
    original,conversion,handoff=(v2_control if version==2 else control)()
    prepared=prepare_pdf_fallback(original,handoff,conversion,"11111111-1111-4111-8111-111111111111",
        accepted_images={conversion.receipt["image_digest"]})
    context=dict(edition_id="22222222-2222-4222-8222-222222222222",processor_key="doc.legacy_parse@1",
        processor_version="1",config_digest="e"*64,role="primary",context=handoff["context"])
    images=dict(artifact_sha=handoff["artifact_sha256"],renderer_version="unpaginated/1",pages=[])
    normalized=dict(tables=[],cells=[],evidence_selectors=[],checks=[],counts=dict(tables=0,cells=0,flags=0))
    manifest=pdf_inputs(parse_inputs(prepared.model,images,context,settings={},code_path=__file__),prepared)
    return original,conversion,prepared,dict(draft=prepared.model,images=images,normalized_tables=normalized,
        reading_context=context,input_manifest=manifest,
        family_update=dict(families=["passages","tables"],pages=None,expected_manifest_sha=None))


@pytest.mark.parametrize("version",[1,2])
def test_pdf_publication_port_accepts_closed_original_transcription(version):
    from railway_engine.documents.legacy.pdf_publication import validate_pdf_request
    validate_pdf_request(pdf_request(version)[3])


@pytest.mark.parametrize("change",["strength","transcription","images","pipeline","original_mime"])
def test_pdf_publication_port_refuses_promoted_or_fabricated_source(change):
    from railway_engine.documents.legacy.pdf_publication import validate_pdf_request
    body=deepcopy(pdf_request()[3])
    if change=="strength":body["draft"]["blocks"][0]["strength"]="native_verified"
    if change=="transcription":body["draft"]["blocks"][0]["flags"].remove("transcription")
    if change=="images":body["images"]["pages"]=[None]
    if change=="pipeline":body["draft"]["parse"]["pipeline_version"]="document-pdf/1"
    if change=="original_mime":body["draft"]["source"]["media_type"]="application/pdf"
    with pytest.raises(ValueError):validate_pdf_request(body)


def test_pdf_default_gate_publishes_nothing(monkeypatch):
    from railway_engine.documents.legacy.pdf_publication import PDFPublisher
    monkeypatch.delenv("RAIL_LEGACY_FORMATS_ENABLED",raising=False)
    original,conversion,prepared,body=pdf_request()
    publisher=PDFPublisher(None,None,prepared,original,conversion.converted)
    with pytest.raises(ValueError,match="legacy publication is disabled"):
        publisher.publish_document(**body)
