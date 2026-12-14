"""Cross-platform qualification harness; owned tiny pairs, no real LO/OCR claims."""
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

import pytest

def script(name):
    path = Path(__file__).resolve().parents[3] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_qualification_source_inventory_uses_portable_posix_paths():
    inventory=script("check_legacy_pdf").inventory()
    assert inventory and all("\\" not in name for name in inventory)


def test_worker_checks_only_portable_contained_source_files(tmp_path):
    check=script("check_legacy_pdf_worker").check_sources
    (tmp_path/"owned.txt").write_bytes(b"owned")
    check({"owned.txt":sha256(b"owned").hexdigest()},tmp_path)
    for name in ("../owned.txt","/owned.txt","folder\\owned.txt"):
        with pytest.raises(ValueError,match="qualification_source_binding"):
            check({name:sha256(b"owned").hexdigest()},tmp_path)


def test_pdf_oracle_allows_line_wraps_but_not_lost_or_changed_words():
    seen=script("check_legacy_pdf_worker").oracle_text_seen
    reference="Die Bahn soll 2028 öffnen; a vasút fejlődik."
    assert seen(reference,["Die Bahn soll 2028", "öffnen; a vasút fejlődik."])
    assert not seen(reference,["Die Bahn soll 2028 öffnen;"])
    assert not seen(reference,["Die Bahn soll 2029 öffnen; a vasút fejlődik."])


def test_resume_accepts_only_the_owned_original_and_approved_converter_image(tmp_path):
    from .legacy_pdf_controls import v2_control
    from railway_engine.documents.legacy.packet import write_packet
    original,conversion,_=v2_control()
    write_packet(tmp_path/"doc",original,conversion)
    module=script("check_legacy_pdf")
    entry=json.loads((module.ROOT/"tests/fixtures/legacy/manifest.json").read_text(encoding="utf-8"))["fixtures"][0]
    assert module.read_owned_packet(tmp_path,entry,conversion.receipt["image_digest"])[0]==original
    with pytest.raises(ValueError,match="qualification_retained_packet_binding"):
        module.read_owned_packet(tmp_path,entry,"sha256:"+"f"*64)


@pytest.mark.parametrize("oracle_ok",[True,False])
def test_full_harness_replays_three_owned_synthetic_representation_pairs(tmp_path,monkeypatch,oracle_ok):
    from railway_engine.documents.legacy.reader_conversion import ReaderFallbackConversion
    from railway_engine.documents.legacy.packet import write_packet
    import railway_engine.documents.legacy.pdf_fallback as fallback
    from .test_legacy_preparation import control
    from .legacy_pdf_controls import control as pdf_control
    from .conftest import TEXT
    module=script("check_legacy_pdf_worker")
    prepare,replay=fallback.prepare_pdf_fallback,fallback.replay_pdf_fallback
    def direct_prepare(*a,**kw):
        kw.setdefault("reader",fallback._extract_pdf_text)
        return prepare(*a,**kw)
    def direct_replay(*a,**kw):
        kw.setdefault("reader",fallback._extract_pdf_text)
        return replay(*a,**kw)
    monkeypatch.setattr(fallback,"prepare_pdf_fallback",direct_prepare)
    monkeypatch.setattr(fallback,"replay_pdf_fallback",direct_replay)
    pdf=pdf_control()[1]
    controls=[]
    for extension in ("doc","xls","ppt"):
        raw,native,handoff=control(extension)
        receipt=deepcopy(pdf.receipt)
        receipt.update(version="legacy-conversion/2",original_sha256=sha256(raw).hexdigest(),
            original_media_type=handoff["media_type"],native_failure=dict(stage="native_reader",code="native_reader_failed",
                artifact_sha256=sha256(native.converted).hexdigest(),reader_version="synthetic-forced-failure/1"))
        write_packet(tmp_path/extension,raw,ReaderFallbackConversion(pdf.converted,receipt,native.converted))
        controls.append(dict(format=extension,expected_quote=TEXT if oracle_ok else "Owned negative oracle missing from the PDF"))
    path=Path(module.__file__)
    (tmp_path/"controls.json").write_text(json.dumps(dict(controls=controls,
        source_hashes={"scripts/"+path.name:sha256(path.read_bytes()).hexdigest()})),encoding="utf-8")
    result=module.qualify(tmp_path)
    assert result["source_hashes_matched"] and len(result["results"])==3
    assert result["full_acceptance"] is False
    assert result["passed"] is oracle_ok
    assert all(TEXT in "\n".join(row["observed_quotes"]) for row in result["results"])
    if not oracle_ok:
        assert all(row["stage"]=="oracle" and row["error_code"]=="qualification_text_oracle" for row in result["results"])
