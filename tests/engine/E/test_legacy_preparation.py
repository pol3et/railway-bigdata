"""Real retained legacy controls; no Docker or model is run by these tests."""
from copy import deepcopy
import json
import os
from pathlib import Path

import pytest

from railway_engine.documents.legacy.boundary import Conversion

EVIDENCE=(Path(os.environ["RAIL_LEGACY_FIXTURE_ROOT"]) if os.environ.get("RAIL_LEGACY_FIXTURE_ROOT")
          else Path(__file__).resolve().parents[3]/"tests/fixtures/legacy")


def control(extension):
    from tests.engine.E.conftest import handoff
    modern={"doc":"docx","xls":"xlsx","ppt":"pptx"}[extension]
    receipt=json.loads((EVIDENCE/(extension+"-receipt.json")).read_text(encoding="utf-8"))
    original=(EVIDENCE/("synthetic."+extension)).read_bytes()
    converted=Conversion((EVIDENCE/("converted."+modern)).read_bytes(),receipt)
    request=handoff.__wrapped__(b"synthetic control")
    request.update(artifact_sha256=receipt["original_sha256"],media_type=receipt["original_media_type"],
                   source_url="https://example.invalid/original."+extension)
    return original,converted,request


def structure_only(data,mime):
    return dict(pipeline="SimplePipeline",backend="synthetic boundary",reader_version="synthetic/1",model_calls=0)


@pytest.mark.parametrize("extension",["doc","xls","ppt"])
def test_legacy_model_keeps_capture_identity_and_downgrades_converted_text(extension):
    from railway_engine.documents.legacy.preparation import prepare_legacy, replay_legacy
    raw,conversion,handoff=control(extension)
    prepared=prepare_legacy(raw,handoff,conversion,"11111111-1111-4111-8111-111111111111",
        accepted_images={conversion.receipt["image_digest"]},reader=structure_only)
    model=prepared.model
    assert model["document_key"]==handoff["artifact_sha256"]
    assert model["source"]["artifact_sha256"]==handoff["artifact_sha256"]
    assert model["source"]["media_type"]==handoff["media_type"]
    assert model["source"]["captured_at"]==handoff["captured_at"]
    assert model["source"]["source_url"]==handoff["source_url"]
    assert model["pages"]==[] and model["parse"]["reader_plan"]==[]
    assert all(b["strength"]=="text_layer_unchecked" and "transcription" in b["flags"] for b in model["blocks"])
    assert all(c["value_num"] is None and c["missing_reason"] is None for t in model["tables"] for c in t["cells"])
    quotes=replay_legacy(raw,conversion.converted,prepared)
    assert quotes==[b["text"] for b in model["blocks"]]
    assert any("Die Bahn soll 2028 öffnen; a vasút fejlődik." in q for q in quotes)
    assert prepared.source_map["converted_sha256"]==conversion.receipt["converted_sha256"]
    assert prepared.source_map["original_sha256"]==handoff["artifact_sha256"]


@pytest.mark.parametrize("alter",["original","converted","image","promoted_receipt"])
def test_legacy_preparation_refuses_changed_bytes_or_unreviewed_conversion(alter):
    from railway_engine.documents.legacy.preparation import prepare_legacy
    raw,conversion,handoff=control("doc")
    receipt=deepcopy(conversion.receipt)
    accepted={receipt["image_digest"]}
    if alter=="original": raw=raw+b"changed"
    if alter=="converted": conversion=Conversion(conversion.converted+b"changed",receipt)
    if alter=="image": accepted={"sha256:"+"f"*64}
    if alter=="promoted_receipt":
        receipt["effective_strength"]="native_verified"
        conversion=Conversion(conversion.converted,receipt)
    with pytest.raises(ValueError,match="legacy_.*binding"):
        prepare_legacy(raw,handoff,conversion,"11111111-1111-4111-8111-111111111111",
                       accepted_images=accepted,reader=structure_only)


def test_legacy_input_manifest_pins_both_bytes_and_preserves_the_original_recipe():
    from railway_engine.documents.legacy.preparation import prepare_legacy, legacy_input_manifest
    from railway_engine.documents.publication.lineage import input_manifest,input_entry
    from railway_engine.documents.parse.publication import canonical_json
    from hashlib import sha256
    raw,conversion,handoff=control("doc")
    prepared=prepare_legacy(raw,handoff,conversion,"11111111-1111-4111-8111-111111111111",
        accepted_images={conversion.receipt["image_digest"]},reader=structure_only)
    body=input_manifest([input_entry(handoff["artifact_sha256"],"data","sha256:"+handoff["artifact_sha256"])],
        processor_key="doc.parse@1",processor_version="1",code_path=__file__,settings={},pages=[],models=[],parents=[])
    original=deepcopy(body)
    result=legacy_input_manifest(body,prepared)
    assert body==original
    assert [e["sha256"] for e in result["inputs"] if e["role"]=="data"]==[handoff["artifact_sha256"]]
    attachments={e["sha256"] for e in result["inputs"] if e["role"]=="attachment"}
    assert attachments=={conversion.receipt["converted_sha256"],sha256(canonical_json(prepared.source_map)).hexdigest(),
        sha256(canonical_json(conversion.receipt)).hexdigest(),sha256(prepared.projection).hexdigest(),
        sha256(canonical_json(prepared.source_map["native"])).hexdigest()}
    assert result["recipe"]["settings"]["legacy"]["converter_image"]==conversion.receipt["image_digest"]
    assert legacy_input_manifest(result,prepared)==result


@pytest.mark.parametrize("extension",["doc","xls","ppt"])
def test_legacy_rows_cite_converted_bytes_without_inventing_an_original_fetch(extension):
    from railway_engine.documents.legacy.preparation import prepare_legacy,legacy_rows
    from railway_engine.documents.news.preparation import parse_result
    from railway_engine.documents.parse.publication import canonical_json
    from hashlib import sha256
    raw,conversion,handoff=control(extension)
    prepared=prepare_legacy(raw,handoff,conversion,"11111111-1111-4111-8111-111111111111",
        accepted_images={conversion.receipt["image_digest"]},reader=structure_only)
    context=dict(edition_id="22222222-2222-4222-8222-222222222222",processor_key="doc.parse@1",
        processor_version="1",config_digest="e"*64,role="primary",context=handoff["context"])
    result=parse_result(prepared.model,sha256(canonical_json(prepared.model)).hexdigest(),0.0)
    rows=legacy_rows(prepared,raw,conversion.converted,context,result,doc_type="report",policy={},
        existing_document=None,lookup_evidence=lambda key:None)
    assert rows["documents"][0]["artifact_sha"]==handoff["artifact_sha256"]
    assert rows["pages"]==[] and rows["table_cells"]==[]
    assert all(e["artifact_sha"]==handoff["artifact_sha256"] for e in rows["evidence"])
    assert all(e["selector_type"]=="text_span" and e["strength"]=="text_layer_unchecked" for e in rows["evidence"])
    assert all(e["original_locator"]["legacy"]["converted_artifact_sha"]==conversion.receipt["converted_sha256"] for e in rows["evidence"])
    from railway_engine.documents.legacy.preparation import transcription_view
    view=transcription_view(prepared)
    for evidence in rows["evidence"]:
        selector=evidence["selector"]
        assert sha256(view.encode()).hexdigest()==selector["text_sha"]
        assert view[selector["char_start"]:selector["char_end"]]==evidence["quote_exact"]
    assert all(p["strength"]=="text_layer_unchecked" and "transcription" in p["flags"] for p in rows["passages"])
    assert all(p["document_id"]==rows["documents"][0]["id"] for p in rows["passages"])
    assert rows["parse_runs"][0]["pipeline_version"]=="document-legacy/1"
    assert rows["parse_runs"][0]["reader_plan"]["legacy"]["original_sha"]==handoff["artifact_sha256"]
    assert rows["parse_runs"][0]["reader_plan"]["legacy"]["converted_sha"]==conversion.receipt["converted_sha256"]
