"""Version-two fallback retains the attempted native artifact and typed failure."""
from copy import deepcopy
from dataclasses import dataclass

from railway_engine.documents.legacy.boundary import Conversion,FORMATS,MAX_BYTES,sha
from railway_engine.documents.legacy.packet import validate_conversion

from .in_container import validate_native_failure


@dataclass(frozen=True)
class ReaderFallbackConversion(Conversion):
    native_attempt:bytes


def validate_reader_fallback(original,conversion):
    receipt=conversion.receipt
    if (not isinstance(receipt,dict) or receipt.get("version")!="legacy-conversion/2"
        or receipt.get("mode")!="pdf_fallback" or receipt.get("converted_media_type")!="application/pdf"):
        raise ValueError("legacy_reader_fallback_binding")
    proof=validate_native_failure(receipt.get("native_failure"))
    attempt=getattr(conversion,"native_attempt",None)
    if (not isinstance(attempt,bytes) or not 0<len(attempt)<=MAX_BYTES or sha(attempt)!=proof["artifact_sha256"]
        or not isinstance(conversion.converted,bytes) or not 0<len(conversion.converted)<=MAX_BYTES
        or sha(conversion.converted)!=receipt.get("converted_sha256")
        or not conversion.converted.startswith(b"%PDF-") or b"%%EOF" not in conversion.converted[-1024:]):
        raise ValueError("legacy_reader_fallback_binding")
    # Reuse the strict v1 original/native admission, rather than parsing an
    # untrusted PDF here. Actual PDF decoding belongs in the bounded PDF child.
    candidate=deepcopy(receipt)
    mime=receipt.get("original_media_type")
    if mime not in FORMATS:raise ValueError("legacy_reader_fallback_binding")
    candidate.update(version="legacy-conversion/1",mode="native",native_failure=None,
                     converted_sha256=sha(attempt),converted_media_type=FORMATS[mime][2])
    validate_conversion(original,Conversion(attempt,candidate))
