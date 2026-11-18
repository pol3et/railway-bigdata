from .legacy_pdf_controls import control,v2_control,native_control
"""Fallback is permitted only for an actual attempted native-reader failure."""
from copy import deepcopy

import pytest


def test_simulated_reader_failure_proof_pins_the_attempted_native_artifact():
    from railway_engine.documents.legacy.native_failure import native_failure_proof
    from railway_engine.documents.parse.readers import ReaderUnavailable
    from railway_engine.documents.native.sources import digest
    raw,conversion=native_control()
    calls=[]
    def reader(data,mime,deadline):
        calls.append((data,mime,deadline))
        raise ReaderUnavailable("native_reader_failed")
    proof=native_failure_proof(raw,"application/msword",conversion,reader=reader,reader_version="synthetic-native/1")
    assert proof["stage"]=="native_reader" and proof["code"]=="native_reader_failed"
    assert proof["artifact_sha256"]==digest(conversion.converted)
    assert proof["reader_version"]=="synthetic-native/1"
    assert calls==[(conversion.converted,conversion.receipt["converted_media_type"],60)]


@pytest.mark.parametrize("outcome",["success","timeout","environment"])
def test_success_timeouts_and_missing_runtime_do_not_authorize_pdf_fallback(outcome):
    from railway_engine.documents.legacy.native_failure import native_failure_proof
    from railway_engine.documents.parse.readers import ReaderUnavailable
    raw,conversion=native_control()
    def reader(*args):
        if outcome=="success":return dict(pipeline="SimplePipeline",model_calls=0)
        raise ReaderUnavailable("native_reader_timeout" if outcome=="timeout" else "native_worker_requires_linux_limits")
    if outcome=="success":assert native_failure_proof(raw,"application/msword",conversion,reader=reader,reader_version="synthetic-native/1") is None
    else:
        with pytest.raises(ValueError,match="legacy_native_probe_unavailable"):
            native_failure_proof(raw,"application/msword",conversion,reader=reader,reader_version="synthetic-native/1")
