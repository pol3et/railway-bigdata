"""Declared MIME, original bytes and bounded package structure must agree."""

from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

import pytest

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures/native"


def inputs():
    return json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))["fixtures"]


@pytest.mark.parametrize("fixture", inputs(), ids=lambda row: row["format"])
def test_supported_native_mime_and_bytes(fixture):
    import hashlib
    from railway_engine.documents.native.admission import admit

    data = (FIXTURES / fixture["path"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == fixture["sha256"]
    spec = admit(data, fixture["media_type"])
    assert spec.name == fixture["format"]
    assert not spec.paginated
    assert spec.option_class and spec.docling_format


def changed_package(name, changes):
    with ZipFile(FIXTURES / name) as source:
        members = {part: source.read(part) for part in source.namelist()}
    members.update(changes)
    out = BytesIO()
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as target:
        for part, data in members.items():
            target.writestr(part, data)
    data = out.getvalue()
    # ZipInfo normalizes Windows separators when authoring. Preserve the
    # malicious filename bytes in both local and central headers, as an archive
    # supplied by an untrusted producer could. Sizes and content CRC stay valid.
    for part in changes:
        if "\\" in part:
            data = data.replace(part.replace("\\", "/").encode(), part.encode())
    return data


@pytest.mark.parametrize("media", ["application/pdf", "application/octet-stream", "text/plain"])
def test_native_path_does_not_guess_unknown_or_pdf_mime(media):
    from railway_engine.documents.native.admission import admit, NativeInputError

    with pytest.raises(NativeInputError):
        admit(b"%PDF not native", media)


def test_docx_mime_refuses_xlsx_package():
    from railway_engine.documents.native.admission import admit, NativeInputError

    with pytest.raises(NativeInputError):
        admit((FIXTURES / "synthetic.xlsx").read_bytes(), inputs()[0]["media_type"])


@pytest.mark.parametrize("part", ["../outside.xml", "/absolute.xml", "C:/outside.xml", "word\\outside.xml"])
def test_archive_path_escape_is_refused(part):
    from railway_engine.documents.native.admission import admit, NativeInputError

    with pytest.raises(NativeInputError, match="native_package_path"):
        admit(changed_package("synthetic.docx", {part: b"<safe/>"}), inputs()[0]["media_type"])


def test_duplicate_archive_members_are_ambiguous():
    from railway_engine.documents.native.admission import admit, NativeInputError

    data = BytesIO((FIXTURES / "synthetic.docx").read_bytes())
    with ZipFile(data, "a") as archive:
        with pytest.warns(UserWarning):
            archive.writestr("word/document.xml", b"duplicate")
    with pytest.raises(NativeInputError):
        admit(data.getvalue(), inputs()[0]["media_type"])


def test_expansion_limit_precedes_native_backend():
    from railway_engine.documents.native.admission import admit, NativeInputError

    data = changed_package("synthetic.docx", {"word/bomb.xml": b"A" * 2_000_000})
    with pytest.raises(NativeInputError, match="native_package_expansion_limit"):
        admit(data, inputs()[0]["media_type"])


@pytest.mark.parametrize("payload", [b'%PDF not text', b'PK\x03\x04not text', b'\x00binary'])
def test_plain_native_formats_refuse_binary_signatures(payload):
    from railway_engine.documents.native.admission import admit, NativeInputError

    with pytest.raises(NativeInputError):
        admit(payload, "text/markdown")


def test_xml_entity_is_not_admitted_for_backend_reparse():
    from railway_engine.documents.native.admission import admit, NativeInputError

    data = b'<!DOCTYPE html [<!ENTITY e SYSTEM "file:///never-read">]><html xmlns="http://www.w3.org/1999/xhtml"><body>&e;</body></html>'
    with pytest.raises(NativeInputError):
        admit(data, "application/xhtml+xml")


def test_empty_and_irregular_csv_are_not_silently_structured():
    from railway_engine.documents.native.admission import admit, NativeInputError

    for data in [b"", b"a,b\n1,2,3\n"]:
        with pytest.raises(NativeInputError):
            admit(data, "text/csv")


def test_ooxml_main_xml_must_match_declared_format():
    from railway_engine.documents.native.admission import admit, NativeInputError

    data = changed_package("synthetic.docx", {"word/document.xml": b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"/>'})
    with pytest.raises(NativeInputError):
        admit(data, inputs()[0]["media_type"])


@pytest.mark.parametrize("part", ["word//ambiguous.xml", "word/vbaProject.bin"])
def test_noncanonical_or_macro_members_are_refused(part):
    from railway_engine.documents.native.admission import admit, NativeInputError

    with pytest.raises(NativeInputError):
        admit(changed_package("synthetic.docx", {part: b"payload"}), inputs()[0]["media_type"])


def test_spine_order_is_original_package_order_not_sorted_names():
    from railway_engine.documents.native.admission import package_members, epub_spine

    members = package_members((FIXTURES / "synthetic.epub").read_bytes())
    assert epub_spine(members) == ["OEBPS/chapter2.xhtml", "OEBPS/chapter1.xhtml"]
