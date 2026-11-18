"""Profile and fallback conformance only; no LibreOffice process runs here."""
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

import pytest


def test_profile_globally_disables_scripts_and_has_no_trusted_locations(tmp_path):
    from railway_engine.documents.legacy.in_container import fresh_profile
    path = fresh_profile(tmp_path / "profile")
    root = ET.parse(path / "user/registrymodifications.xcu").getroot()
    ns = "{http://openoffice.org/2001/registry}"
    props = {p.get(ns+"name"):p for p in root.iter("prop")}
    assert props["DisableMacrosExecution"].findtext("value") == "true"
    assert props["MacroSecurityLevel"].findtext("value") == "3"
    assert not list(props["SecureURL"].find("value"))
    assert not props["SecureURL"].findtext("value")
    assert all(p.get(ns+"finalized") == "true" for p in props.values())
    with pytest.raises(ValueError, match="legacy_profile_not_fresh"):
        fresh_profile(path)


def test_native_conversion_is_first_and_only_default_attempt(tmp_path):
    from railway_engine.documents.legacy.in_container import convert_file
    source = tmp_path / "input.doc"
    source.write_bytes(b"synthetic OLE control")
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        assert "--headless" in command and "--convert-to" in command
        assert not any("macro://" in arg for arg in command)
        assert 0 < kwargs["timeout"] <= 45
        assert kwargs["env"]["HOME"] == str(tmp_path)
        assert "RAIL_DATABASE_URL" not in kwargs["env"]
        out = Path(command[command.index("--outdir")+1])
        (out / "input.docx").write_bytes(b"synthetic conversion; host must validate native MIME")
        return subprocess.CompletedProcess(command, 0)
    result = convert_file(source, "doc", tmp_path, runner=run, version="LibreOffice synthetic-test/1")
    assert len(calls) == 1 and calls[0][calls[0].index("--convert-to")+1] == "docx"
    assert result["mode"] == "native" and result["native_failure"] is None


def test_explicit_pdf_fallback_retains_the_failed_native_attempt(tmp_path):
    from railway_engine.documents.legacy.in_container import convert_file
    source = tmp_path / "input.xls"
    source.write_bytes(b"synthetic OLE control")
    calls = []
    def run(command, **kwargs):
        target = command[command.index("--convert-to")+1]
        calls.append(target)
        if target == "xlsx":
            return subprocess.CompletedProcess(command, 1)
        out = Path(command[command.index("--outdir")+1])
        (out / "input.pdf").write_bytes(b"%PDF-synthetic; host must validate PDF")
        return subprocess.CompletedProcess(command, 0)
    result = convert_file(source, "xls", tmp_path, allow_pdf=True, runner=run, version="LibreOffice synthetic-test/1")
    assert calls == ["xlsx", "pdf"]
    assert result["mode"] == "pdf_fallback" and result["native_failure"] == "native_conversion_failed"


def test_timeout_does_not_start_another_renderer(tmp_path):
    from railway_engine.documents.legacy.in_container import convert_file
    source = tmp_path / "input.ppt"
    source.write_bytes(b"synthetic OLE control")
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        raise subprocess.TimeoutExpired(command, 1)
    with pytest.raises(ValueError, match="legacy_worker_timeout"):
        convert_file(source, "ppt", tmp_path, allow_pdf=True, runner=run, version="LibreOffice synthetic-test/1")
    assert len(calls) == 1
