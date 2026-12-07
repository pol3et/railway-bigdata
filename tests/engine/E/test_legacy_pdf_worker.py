"""Simulated child boundary checks; actual POSIX execution remains a Linux gate."""
import json
from pathlib import Path
import subprocess

import pytest


def test_pdf_child_has_bounds_no_secrets_and_a_closed_response(tmp_path,monkeypatch):
    import railway_engine.documents.legacy.pdf_worker as pdf_worker
    monkeypatch.setattr(pdf_worker,"LINUX",True)
    monkeypatch.setenv("EXAMPLE_MODEL_KEY","synthetic-do-not-forward")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "caller-path"))
    calls=[]
    def run(command,**kwargs):
        calls.append(command)
        assert "EXAMPLE_MODEL_KEY" not in kwargs["env"]
        assert "RAIL_DATABASE_URL" not in kwargs["env"]
        assert Path(kwargs["env"]["PYTHONPATH"]) == Path(pdf_worker.__file__).resolve().parents[3]
        assert kwargs["timeout"]<=30 and command[-1]=="768"
        kwargs["stdout"].write(json.dumps(dict(reader=pdf_worker.READER,pages=["owned synthetic text"])).encode())
        return subprocess.CompletedProcess(command,0)
    monkeypatch.setattr(pdf_worker.subprocess,"run",run)
    assert pdf_worker.PDFTextReader(output_root=tmp_path).read(b"%PDF-owned-control")==dict(reader=pdf_worker.READER,pages=["owned synthetic text"])
    assert len(calls)==1 and list(tmp_path.iterdir())==[]


def test_pdf_child_timeout_returns_a_static_refusal_and_cleans_scratch(tmp_path,monkeypatch):
    import railway_engine.documents.legacy.pdf_worker as pdf_worker
    monkeypatch.setattr(pdf_worker,"LINUX",True)
    def run(command,**kwargs):raise subprocess.TimeoutExpired(command,1)
    monkeypatch.setattr(pdf_worker.subprocess,"run",run)
    with pytest.raises(ValueError,match="legacy_pdf_reader_timeout"):
        pdf_worker.PDFTextReader(output_root=tmp_path).read(b"%PDF-owned-control")
    assert list(tmp_path.iterdir())==[]
