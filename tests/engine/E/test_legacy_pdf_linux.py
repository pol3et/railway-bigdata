"""Real bounded PDF child controls; these never claim LibreOffice accuracy."""
from io import BytesIO
import sys

import pytest
from pypdf import PdfReader,PdfWriter

pytestmark=pytest.mark.skipif(not sys.platform.startswith("linux"),reason="Linux resource limits required")


def test_actual_pdf_child_extracts_retained_control_and_cleans_temporary_files(pdf_bytes,tmp_path,monkeypatch):
    from railway_engine.documents.legacy.pdf_worker import PDFTextReader,READER
    from .conftest import TEXT
    monkeypatch.setenv("RAIL_DATABASE_URL","must-not-reach-reader")
    root=tmp_path/"pdf-children"
    result=PDFTextReader(output_root=root).read(pdf_bytes)
    assert result["reader"]==READER and len(result["pages"])==3
    assert TEXT in result["pages"][0] and result["pages"][2]==""
    assert list(root.iterdir())==[]


@pytest.mark.parametrize("kind",["encrypted","broken","too_many_pages"])
def test_actual_pdf_child_refuses_unusable_inputs_without_leaving_files(kind,pdf_bytes,tmp_path):
    from railway_engine.documents.legacy.pdf_worker import PDFTextReader
    writer=PdfWriter()
    if kind=="encrypted":
        writer.append(PdfReader(BytesIO(pdf_bytes)))
        writer.encrypt("owned-control-password")
    elif kind=="too_many_pages":
        for _ in range(257):writer.add_blank_page(width=10,height=10)
    stream=BytesIO();writer.write(stream)
    data=b"%PDF-1.7\nbroken\n%%EOF\n" if kind=="broken" else stream.getvalue()
    root=tmp_path/"pdf-children"
    with pytest.raises(ValueError,match="legacy_pdf_reader_failed"):
        PDFTextReader(output_root=root).read(data)
    assert list(root.iterdir())==[]
