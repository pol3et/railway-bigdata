"""Converter protocol controls; the subprocess is simulated, no LO is launched."""
from pathlib import Path
import subprocess

import pytest


def proof():
    return dict(stage="native_reader",code="native_reader_failed",artifact_sha256="a"*64,reader_version="synthetic-native/1")


def test_v2_pdf_fallback_records_the_already_failed_native_reader(tmp_path):
    from railway_engine.documents.legacy.in_container import convert_file
    source=tmp_path/"input.doc";source.write_bytes(b"owned synthetic control")
    calls=[]
    def run(command,**kwargs):
        target=command[command.index("--convert-to")+1];calls.append(target)
        assert target=="pdf"
        (Path(command[command.index("--outdir")+1])/"input.pdf").write_bytes(b"%PDF-owned-control-host-must-validate")
        return subprocess.CompletedProcess(command,0)
    result=convert_file(source,"doc",tmp_path,allow_pdf=True,native_failure=proof(),runner=run,version="LibreOffice synthetic-control/1")
    assert calls==["pdf"] and result["version"]=="legacy-conversion/2"
    assert result["native_failure"]==proof() and result["mode"]=="pdf_fallback"


@pytest.mark.parametrize("case",["no_permission","wrong_code","extra_control"])
def test_invalid_native_failure_cannot_start_a_renderer(case,tmp_path):
    from railway_engine.documents.legacy.in_container import convert_file
    source=tmp_path/"input.doc";source.write_bytes(b"owned synthetic control")
    value=proof()
    if case=="wrong_code":value["code"]="native_reader_timeout"
    elif case=="extra_control":value["allow_macros"]=True
    def forbidden(*args,**kwargs):raise AssertionError("invalid request started a renderer")
    with pytest.raises(ValueError,match="legacy_"):
        convert_file(source,"doc",tmp_path,allow_pdf=case!="no_permission",native_failure=value,runner=forbidden,version="LibreOffice synthetic-control/1")
