"""Simulated OCI replies verify native-first fallback sequencing and lineage."""
import base64
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from .legacy_pdf_controls import control
from .legacy_pdf_controls import native_control


@pytest.mark.parametrize("outcome",["success","failure","timeout","unavailable"])
def test_operator_fallback_requires_an_actual_probe_and_preserves_both_outputs(outcome,tmp_path):
    from railway_engine.documents.legacy.operator_converter import OperatorConverter
    from railway_engine.documents.parse.readers import ReaderUnavailable
    original,native=native_control()
    pdf=control()[1].converted
    calls=[]
    def invoke(command,**kwargs):
        calls.append(command)
        forced=[arg for arg in command if arg.startswith("--native-reader-failure=")]
        failure=json.loads(base64.b64decode(forced[0].split("=",1)[1],altchars=b'-_')) if forced else None
        data=pdf if forced else native.converted
        return json.dumps(dict(version="legacy-conversion/2" if forced else "legacy-conversion/1",
            original_sha256=sha256(original).hexdigest(),converted_sha256=sha256(data).hexdigest(),
            converted_media_type="application/pdf" if forced else native.receipt["converted_media_type"],
            converter_version="LibreOffice synthetic-control/1",mode="pdf_fallback" if forced else "native",
            native_failure=failure,content=base64.b64encode(data).decode())).encode()
    def reader(data,mime,deadline):
        assert data==native.converted
        if outcome=="success":return dict(pipeline="SimplePipeline",model_calls=0)
        code={"failure":"native_reader_failed","timeout":"native_reader_timeout","unavailable":"native_worker_requires_linux_limits"}[outcome]
        raise ReaderUnavailable(code)
    converter=OperatorConverter("sha256:"+"a"*64,output_root=tmp_path,invoke=invoke)
    if outcome in {"timeout","unavailable"}:
        with pytest.raises(ValueError,match="legacy_native_probe_unavailable"):
            converter.convert(original,"application/msword",allow_pdf=True,reader=reader,reader_version="synthetic-native/1")
        assert len(calls)==1
    else:
        result=converter.convert(original,"application/msword",allow_pdf=True,reader=reader,reader_version="synthetic-native/1")
        if outcome=="success":assert len(calls)==1 and result.receipt["mode"]=="native"
        else:
            assert len(calls)==2 and result.receipt["version"]=="legacy-conversion/2"
            assert result.native_attempt==native.converted and result.converted==pdf
            assert result.receipt["native_failure"]["reader_version"]=="synthetic-native/1"
    assert list(tmp_path.iterdir())==[]
