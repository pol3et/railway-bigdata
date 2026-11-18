from .legacy_pdf_controls import control,v2_control,native_control
"""Synthetic representation pairs, not LibreOffice conversion accuracy oracles."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest


def test_fallback_is_a_weak_unpaginated_transcription_of_the_converted_pdf():
    from .legacy_pdf_controls import prepare_pdf_fallback,replay_pdf_fallback,transcription_view
    original,conversion,handoff=control()
    prepared=prepare_pdf_fallback(original,handoff,conversion,"11111111-1111-4111-8111-111111111111",
        accepted_images={conversion.receipt["image_digest"]})
    model=prepared.model
    assert model["document_key"]==handoff["artifact_sha256"]
    assert model["source"]["source_url"]==handoff["source_url"]
    assert model["source"]["media_type"]=="application/msword"
    assert model["pages"]==[] and model["parse"]["reader_plan"]==[] and model["tables"]==[]
    assert model["parse"]["pipeline_version"]=="document-legacy-pdf/1"
    assert prepared.source_map["pdf"]["page_count"]==3  # Converted representation only.
    assert all(b["strength"]=="text_layer_unchecked" and "transcription" in b["flags"] for b in model["blocks"])
    assert all(r["kind"]=="html" for b in model["blocks"] for r in b["regions"])
    assert replay_pdf_fallback(original,conversion.converted,prepared)==[b["text"] for b in model["blocks"]]
    assert "123.45 EUR" in transcription_view(prepared)  # Text, never a qualified cell.


@pytest.mark.parametrize("change",["reason","image","original","pdf"])
def test_fallback_requires_a_failed_native_attempt_and_bound_retained_bytes(change):
    from .legacy_pdf_controls import prepare_pdf_fallback
    from railway_engine.documents.legacy.boundary import Conversion
    original,conversion,handoff=control()
    receipt=deepcopy(conversion.receipt)
    accepted={receipt["image_digest"]}
    if change=="reason":receipt["native_failure"]=None
    elif change=="image":accepted={"sha256:"+"f"*64}
    elif change=="original":original+=b"changed"
    else:conversion=Conversion(conversion.converted+b"changed",receipt)
    with pytest.raises(ValueError,match="legacy_"):
        prepare_pdf_fallback(original,handoff,Conversion(conversion.converted,receipt),
            "11111111-1111-4111-8111-111111111111",accepted_images=accepted)


@pytest.mark.parametrize("change",["promoted","page_zero","wrong_span","geometry","changed_projection"])
def test_replay_refuses_strength_offsets_or_fake_original_geometry(change):
    from dataclasses import replace
    from .legacy_pdf_controls import prepare_pdf_fallback,replay_pdf_fallback,descriptor
    original,conversion,handoff=control()
    prepared=prepare_pdf_fallback(original,handoff,conversion,"11111111-1111-4111-8111-111111111111",
        accepted_images={conversion.receipt["image_digest"]})
    altered=replace(prepared,model=deepcopy(prepared.model),source_map=deepcopy(prepared.source_map))
    if change=="promoted":altered.model["blocks"][0]["strength"]="native_verified"
    elif change=="page_zero":
        altered.source_map["pdf"]["blocks"]["b0"]["converted_page"]=0
        altered.source_map["transcription"]=descriptor(altered.model,altered.source_map)
    elif change=="wrong_span":altered.model["blocks"][0]["char_span"]["start"]=1
    elif change=="geometry":altered.model["blocks"][0]["regions"]=[dict(kind="pdf",page=1)]
    else:altered=replace(altered,projection=altered.projection+b"changed")
    with pytest.raises(ValueError,match="legacy_pdf_"):
        replay_pdf_fallback(original,conversion.converted,altered)
