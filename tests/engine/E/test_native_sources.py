"""Source-bound anchors are independent of Docling's normalized rendering."""

from copy import deepcopy
import hashlib

import pytest

from .test_native_admission import FIXTURES, inputs, changed_package


@pytest.mark.parametrize("fixture", inputs(), ids=lambda row: row["format"])
def test_original_fragments_replay_without_pages(fixture):
    from railway_engine.documents.native.sources import extract_source, anchor, replay
    from railway_engine.documents.parse.contracts import validate

    data = (FIXTURES / fixture["path"]).read_bytes()
    source = extract_source(data, fixture["media_type"])
    matches = [f for f in source["fragments"] if fixture["expected_quote"] in f["text"]]
    assert matches
    for fragment in source["fragments"]:
        if not fragment["text"]:
            continue
        locator = anchor(source, fragment, 0, min(1800, len(fragment["text"])))
        validate("locator", locator["selector"])
        assert replay(data, locator) == locator["quote"]["exact"]
        assert locator["artifact_sha256"] == hashlib.sha256(data).hexdigest()
        assert locator["parser_version"]
        assert "page" not in locator and "bbox" not in locator
        assert locator["path"]
        if fixture["format"] in {"docx", "xlsx", "pptx", "odt", "ods", "odp", "epub"}:
            assert locator["member"]


def test_repeated_docx_paragraphs_have_distinct_original_identities():
    from railway_engine.documents.native.sources import extract_source, anchor

    fixture = inputs()[0]
    source = extract_source((FIXTURES / fixture["path"]).read_bytes(), fixture["media_type"])
    matches = [f for f in source["fragments"] if f["text"] == fixture["expected_quote"]]
    assert len(matches) == 2
    a, b = [anchor(source, f) for f in matches]
    assert a["path"] != b["path"]
    assert a["selector"] != b["selector"]
    assert a["selector"]["selector_type"] == "office_paragraph"


def test_unicode_offsets_are_codepoints_in_original_paragraph():
    from railway_engine.documents.native.sources import extract_source, anchor, replay

    fixture = inputs()[0]
    data = (FIXTURES / fixture["path"]).read_bytes()
    source = extract_source(data, fixture["media_type"])
    fragment = next(f for f in source["fragments"] if "vasút" in f["text"])
    start = fragment["text"].index("vasút")
    locator = anchor(source, fragment, start, start + 5)
    assert replay(data, locator) == "vasút"
    assert locator["span"] == {"start": start, "end": start + 5}
    assert locator["quote"]["prefix"].endswith("a ")


@pytest.mark.parametrize("field", ["artifact_sha256", "path", "parser_version", "quote"])
def test_replay_refuses_tampered_binding(field):
    from railway_engine.documents.native.sources import extract_source, anchor, replay

    fixture = inputs()[0]
    data = (FIXTURES / fixture["path"]).read_bytes()
    source = extract_source(data, fixture["media_type"])
    locator = deepcopy(anchor(source, source["fragments"][1]))
    locator[field] = {"prefix": "", "exact": "invented", "suffix": ""} if field == "quote" else "wrong"
    with pytest.raises(ValueError, match="native_.*mismatch"):
        replay(data, locator)


def test_epub_fragments_follow_spine_and_disambiguate_members():
    from railway_engine.documents.native.sources import extract_source

    fixture = next(f for f in inputs() if f["format"] == "epub")
    source = extract_source((FIXTURES / fixture["path"]).read_bytes(), fixture["media_type"])
    assert [f["member"] for f in source["fragments"]] == [
        "OEBPS/chapter2.xhtml", "OEBPS/chapter2.xhtml",
        "OEBPS/chapter1.xhtml", "OEBPS/chapter1.xhtml",
    ]


def test_sheet_cells_preserve_typed_values_and_never_evaluate_formula():
    from railway_engine.documents.native.sources import extract_source, anchor

    fixture = next(f for f in inputs() if f["format"] == "xlsx")
    source = extract_source((FIXTURES / fixture["path"]).read_bytes(), fixture["media_type"])
    cells = {f["cell"]["address"]: f for f in source["fragments"]}
    assert cells["A2"]["typed"] == {"type": "n", "value": "2025", "formula": None}
    assert cells["B2"]["text"] == "1 234,50"
    assert cells["B3"]["typed"] == {"type": "n", "value": None, "formula": "1+2"}
    assert cells["B3"]["text"] == "1+2"
    assert anchor(source, cells["B2"])["selector"] == {
        "selector_type": "sheet_cell", "workbook_member": "xl/worksheets/sheet1.xml",
        "sheet": "Vasút", "cell": "B2",
    }


def test_ods_keeps_stored_number_separate_from_display():
    from railway_engine.documents.native.sources import extract_source

    fixture = next(f for f in inputs() if f["format"] == "ods")
    source = extract_source((FIXTURES / fixture["path"]).read_bytes(), fixture["media_type"])
    cell = next(f for f in source["fragments"] if f["cell"]["address"] == "B2")
    assert cell["text"] == "1 234,50"
    assert cell["typed"]["value"] == "1234.50"


@pytest.mark.parametrize("tag,repeated_tag,addresses,expected_text,shifted_cell,cell_count", [
    (b"<table:table-row>", b'<table:table-row table:number-rows-repeated="2">',
     ("A1", "A2"), "Év", "B3", 7),
    (b'<table:table-cell office:value-type="float" office:value="2025">',
     b'<table:table-cell table:number-columns-repeated="2" office:value-type="float" office:value="2025">',
     ("A2", "B2"), "2025", "C2", 6),
], ids=["repeated-row", "repeated-column"])
def test_ods_repeated_cells_have_distinct_replayable_addresses(
    tag, repeated_tag, addresses, expected_text, shifted_cell, cell_count
):
    from io import BytesIO
    from zipfile import ZipFile

    from railway_engine.documents.native.admission import admit
    from railway_engine.documents.native.sources import anchor, extract_source, replay_many

    fixture = next(f for f in inputs() if f["format"] == "ods")
    output = BytesIO()
    with ZipFile(FIXTURES / fixture["path"]) as archive, ZipFile(output, "w") as target:
        for item in archive.infolist():
            data = archive.read(item.filename)
            if item.filename == "content.xml":
                assert tag in data
                data = data.replace(tag, repeated_tag, 1)
            target.writestr(item, data)
    raw = output.getvalue()
    assert admit(raw, fixture["media_type"]).name == "ods"

    source = extract_source(raw, fixture["media_type"])
    cells = {fragment["cell"]["address"]: fragment for fragment in source["fragments"]}
    assert len(cells) == len(source["fragments"]) == cell_count
    first, second = (cells[address] for address in addresses)
    assert first["path"] == second["path"]
    assert first["text"] == second["text"] == expected_text
    assert first["typed"] == second["typed"]
    anchors = [anchor(source, cell) for cell in (first, second, cells[shifted_cell])]
    assert [locator["selector"]["cell"] for locator in anchors] == [*addresses, shifted_cell]
    assert replay_many(raw, anchors) == [expected_text, expected_text, "1 234,50"]
    assert cells[shifted_cell]["typed"]["value"] == "1234.50"


def test_markdown_projection_is_deterministic_and_original_bound():
    from railway_engine.documents.native.sources import extract_source, projection

    fixture = next(f for f in inputs() if f["format"] == "md")
    data = (FIXTURES / fixture["path"]).read_bytes()
    source = extract_source(data, fixture["media_type"])
    first = projection(source)
    assert first == projection(extract_source(data, fixture["media_type"]))
    assert first["source_map"]["artifact_sha256"] == fixture["sha256"]
    assert first["source_map"]["projection_sha256"] == hashlib.sha256(first["xhtml"]).hexdigest()
    assert fixture["expected_quote"] in first["xhtml"].decode()


def test_astral_unicode_span_uses_codepoints_not_utf16_or_bytes():
    from railway_engine.documents.native.sources import extract_source, anchor, replay

    data = "😀 vasút\n".encode()
    source = extract_source(data, "text/markdown")
    location = anchor(source, source["fragments"][0], 2, 7)
    assert replay(data, location) == "vasút"
    assert location["selector"]["char_start"] == 2


@pytest.mark.parametrize("count", ["-1", "50001", "not-a-number", "9" * 800],
                         ids=["negative", "limit", "non-numeric", "huge-integer"])
def test_ods_expansion_errors_have_static_reasons(count):
    from railway_engine.documents.native.admission import package_members
    from railway_engine.documents.native.sources import extract_source
    from zipfile import ZipFile
    from io import BytesIO

    fixture = next(f for f in inputs() if f["format"] == "ods")
    members = package_members((FIXTURES / fixture["path"]).read_bytes())
    members["content.xml"] = members["content.xml"].replace(
        b"<table:table-row>", ('<table:table-row table:number-rows-repeated="' + count + '">').encode(), 1)
    stream = BytesIO()
    # Keep ODF's first stored mimetype; only the original XML count is mutated.
    with ZipFile(stream, "w") as archive:
        for key, data in members.items():
            archive.writestr(key, data)
    with pytest.raises(ValueError, match="^native_sheet_expansion_limit$"):
        extract_source(stream.getvalue(), fixture["media_type"])


def test_bulk_replay_decodes_package_once(monkeypatch):
    from railway_engine.documents.native import sources

    fixture = inputs()[0]
    data = (FIXTURES / fixture["path"]).read_bytes()
    source = sources.extract_source(data, fixture["media_type"])
    anchors = [sources.anchor(source, f) for f in source["fragments"]]
    extract = sources.extract_source
    calls = []
    def observed(*args):
        calls.append(1)
        return extract(*args)
    monkeypatch.setattr(sources, "extract_source", observed)
    assert sources.replay_many(data, anchors) == [f["text"] for f in source["fragments"]]
    assert len(calls) == 1


def test_repeated_chunks_inside_one_html_element_keep_unique_selectors():
    from railway_engine.documents.native.sources import extract_source, anchor, replay_many

    data = ('<html><body><p>' + 'abc ' * 1800 + '</p></body></html>').encode()
    source = extract_source(data, "text/html")
    fragment = source["fragments"][0]
    a = anchor(source, fragment, 1800, 3600)
    b = anchor(source, fragment, 3600, 5400)
    assert a["quote"] == b["quote"]
    assert a["selector"] != b["selector"]
    assert replay_many(data, [a, b]) == [fragment["text"][1800:3600], fragment["text"][3600:5400]]


def test_empty_cell_is_a_replayable_state_not_an_invented_number():
    from railway_engine.documents.native.sources import extract_source, anchor, replay

    fixture = next(f for f in inputs() if f["format"] == "xlsx")
    data = (FIXTURES / fixture["path"]).read_bytes()
    source = extract_source(data, fixture["media_type"])
    empty = next(f for f in source["fragments"] if f["text"] == "")
    location = anchor(source, empty)
    assert location["span"] == {"start":0, "end":0}
    assert replay(data, location) == ""


def test_uncached_formula_quote_is_literal_xml_text(handoff):
    from railway_engine.documents.native.admission import package_members, safe_xml
    from railway_engine.documents.native.sources import extract_source

    fixture = next(f for f in inputs() if f["format"] == "xlsx")
    data = (FIXTURES / fixture["path"]).read_bytes()
    worksheet = safe_xml(package_members(data)["xl/worksheets/sheet1.xml"])
    ns = {"s":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    literal = worksheet.xpath('string(s:sheetData/s:row/s:c[@r="B3"]/s:f)', namespaces=ns)
    source = extract_source(data, fixture["media_type"])
    cell = next(f for f in source["fragments"] if f["cell"]["address"] == "B3")
    assert literal == "1+2"
    assert cell["text"] == literal
    assert cell["typed"]["value"] is None
