"""Owned synthetic controls; direct PDF decoding is for these tiny tests only."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from railway_engine.documents.legacy.boundary import Conversion,POLICY
from railway_engine.documents.legacy.pdf_fallback import (
    prepare_pdf_fallback as _prepare,replay_pdf_fallback as _replay,
    transcription_view,descriptor,_extract_pdf_text)

def prepare_pdf_fallback(*args,**kwargs):
    kwargs.setdefault("reader",_extract_pdf_text)
    return _prepare(*args,**kwargs)

def replay_pdf_fallback(*args,**kwargs):
    kwargs.setdefault("reader",_extract_pdf_text)
    return _replay(*args,**kwargs)

def control():
    from tests.engine.E.conftest import pdf_bytes,handoff
    from railway_engine.documents.legacy.boundary import Conversion,POLICY
    root=Path(__file__).resolve().parents[3]/"tests/fixtures/legacy"
    original=(root/"synthetic.doc").read_bytes()
    converted=pdf_bytes.__wrapped__()
    request=handoff.__wrapped__(converted)
    request.update(artifact_sha256=sha256(original).hexdigest(),media_type="application/msword",
                   source_url="https://example.invalid/synthetic-fallback.doc")
    receipt=dict(version="legacy-conversion/1",original_sha256=sha256(original).hexdigest(),
        converted_sha256=sha256(converted).hexdigest(),converted_media_type="application/pdf",
        original_media_type="application/msword",image_digest="sha256:"+"a"*64,
        converter_version="LibreOffice synthetic-control/1",mode="pdf_fallback",
        native_failure="native_conversion_failed",policy=deepcopy(POLICY),
        effective_strength="text_layer_unchecked",numeric_eligibility="unqualified")
    return original,Conversion(converted,receipt),request


def v2_control():
    from railway_engine.documents.legacy.reader_conversion import ReaderFallbackConversion
    original,conversion,handoff=control()
    native=(Path(__file__).resolve().parents[3]/"tests/fixtures/legacy/converted.docx").read_bytes()
    receipt=deepcopy(conversion.receipt)
    receipt.update(version="legacy-conversion/2",native_failure=dict(stage="native_reader",code="native_reader_failed",
        artifact_sha256=sha256(native).hexdigest(),reader_version="synthetic-native/1"))
    return original,ReaderFallbackConversion(conversion.converted,receipt,native),handoff


def native_control():
    from .test_legacy_preparation import control as office
    raw,conversion,handoff=office("doc")
    return raw,conversion
