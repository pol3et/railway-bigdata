from .legacy_pdf_controls import control,v2_control,native_control
"""Version-two controls retain the failed native artifact, not just its label."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

from .legacy_pdf_controls import control


def test_reader_failure_conversion_retains_and_replays_the_exact_native_candidate():
    from railway_engine.documents.legacy.reader_conversion import validate_reader_fallback
    from .legacy_pdf_controls import prepare_pdf_fallback,replay_pdf_fallback
    from railway_engine.documents.legacy.pdf_publication import pdf_inputs
    from railway_engine.documents.publication.lineage import input_manifest,input_entry
    original,conversion,handoff=v2_control()
    validate_reader_fallback(original,conversion)
    prepared=prepare_pdf_fallback(original,handoff,conversion,"11111111-1111-4111-8111-111111111111",
        accepted_images={conversion.receipt["image_digest"]})
    assert replay_pdf_fallback(original,conversion.converted,prepared)
    body=input_manifest([input_entry(handoff["artifact_sha256"],"data","sha256:"+handoff["artifact_sha256"])],
        processor_key="doc.legacy_parse@1",processor_version="1",code_path=__file__,settings={},pages=[],models=[],parents=[])
    result=pdf_inputs(body,prepared)
    assert len([entry for entry in result["inputs"] if entry["role"]=="attachment"])==6
    assert conversion.receipt["native_failure"]["artifact_sha256"] in {e["sha256"] for e in result["inputs"]}


@pytest.mark.parametrize("change",["changed_native","missing_native","timeout","extra_control"])
def test_version_two_refuses_unbound_or_unqualified_native_attempts(change):
    from railway_engine.documents.legacy.reader_conversion import ReaderFallbackConversion,validate_reader_fallback
    original,conversion,handoff=v2_control()
    receipt=deepcopy(conversion.receipt);native=conversion.native_attempt
    if change=="changed_native":native+=b"changed"
    elif change=="missing_native":native=b""
    elif change=="timeout":receipt["native_failure"]["code"]="native_reader_timeout"
    else:receipt["native_failure"]["enable_macros"]=True
    with pytest.raises(ValueError,match="legacy_"):
        validate_reader_fallback(original,ReaderFallbackConversion(conversion.converted,receipt,native))
