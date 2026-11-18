"""Uninstalled legacy publication port and its fail-closed boundary."""
from copy import deepcopy
import os

import pytest

from .test_legacy_preparation import control,structure_only


def request():
    from railway_engine.documents.legacy.preparation import prepare_legacy,legacy_input_manifest
    from railway_engine.documents.publication.lineage import parse_inputs
    raw,conversion,handoff=control("doc")
    prepared=prepare_legacy(raw,handoff,conversion,"11111111-1111-4111-8111-111111111111",
        accepted_images={conversion.receipt["image_digest"]},reader=structure_only)
    context=dict(edition_id="22222222-2222-4222-8222-222222222222",processor_key="doc.parse@1",
        processor_version="1",config_digest="e"*64,role="primary",context=handoff["context"])
    images=dict(artifact_sha=handoff["artifact_sha256"],renderer_version="unpaginated/1",pages=[])
    cells=[c for t in prepared.model["tables"] for c in t["cells"]]
    normalized=dict(tables=deepcopy(prepared.model["tables"]),cells=deepcopy(cells),evidence_selectors=[],
        checks=[check for t in prepared.model["tables"] for check in t["checks"]],
        counts=dict(tables=len(prepared.model["tables"]),cells=len(cells),flags=sum(len(c["flags"]) for c in cells)))
    body=legacy_input_manifest(parse_inputs(prepared.model,images,context,settings={},code_path=__file__),prepared)
    return raw,conversion,prepared,dict(draft=prepared.model,images=images,normalized_tables=normalized,
        reading_context=context,input_manifest=body,family_update=dict(families=["passages","tables"],pages=None,expected_manifest_sha=None))


def test_legacy_publication_port_accepts_weak_original_reading_and_no_pages():
    from railway_engine.documents.legacy.publication import validate_request
    raw,conversion,prepared,body=request()
    validate_request(body)


@pytest.mark.parametrize("field",["pipeline","pages","mime","extra"])
def test_legacy_publication_port_refuses_other_reader_contracts(field):
    from railway_engine.documents.legacy.publication import validate_request
    raw,conversion,prepared,body=request()
    body=deepcopy(body)
    if field=="pipeline": body["draft"]["parse"]["pipeline_version"]="document-native/1"
    if field=="pages": body["images"]["pages"]=[None]
    if field=="mime": body["draft"]["source"]["media_type"]="application/pdf"
    if field=="extra": body["override"]=True
    with pytest.raises(ValueError,match="legacy publication contract"):
        validate_request(body)


def test_legacy_default_gate_starts_no_publication(monkeypatch):
    from railway_engine.documents.legacy.publication import LegacyPublisher
    monkeypatch.delenv("RAIL_LEGACY_FORMATS_ENABLED",raising=False)
    raw,conversion,prepared,body=request()
    publisher=LegacyPublisher(None,None,prepared,raw,conversion.converted)
    with pytest.raises(ValueError,match="legacy publication is disabled"):
        publisher.publish_document(**body)
