"""Operator-side native probe; timeouts/missing prerequisites never start PDF."""
from importlib.metadata import version

from railway_engine.documents.legacy.packet import validate_conversion
from railway_engine.documents.native.worker import NativeReader
from railway_engine.documents.parse.readers import ReaderUnavailable


def native_failure_proof(original,mime,conversion,*,reader=None,reader_version=None):
    validate_conversion(original,conversion)
    if conversion.receipt["mode"]!="native" or conversion.receipt["original_media_type"]!=mime:
        raise ValueError("legacy_native_attempt_binding")
    if reader is not None and not reader_version:
        raise ValueError("legacy_native_probe_version_required")
    reader=reader or NativeReader().read
    reader_version=reader_version or "docling/"+version("docling")
    try:
        result=reader(conversion.converted,conversion.receipt["converted_media_type"],60)
    except ReaderUnavailable as exc:
        if str(exc)!="native_reader_failed":raise ValueError("legacy_native_probe_unavailable") from None
        return dict(stage="native_reader",code="native_reader_failed",
                    artifact_sha256=conversion.receipt["converted_sha256"],reader_version=reader_version)
    if result.get("pipeline")!="SimplePipeline" or result.get("model_calls")!=0:
        raise ValueError("legacy_native_probe_unavailable")
    return None
