"""Native grids bind source elements, never synthetic PDF geometry."""
from copy import deepcopy
from uuid import uuid4

import pytest

from .test_native_admission import FIXTURES, inputs, changed_package
from .test_native_preparation import native_handoff, structure_only


@pytest.mark.parametrize("format", ["docx", "pptx"])
def test_office_tables_retain_original_cells_and_paragraph_selectors(format, handoff):
    from railway_engine.documents.native.preparation import prepare_native
    from railway_engine.documents.native.sources import replay_many

    fixture = next(f for f in inputs() if f["format"] == format)
    raw = (FIXTURES / fixture["path"]).read_bytes()
    prepared = prepare_native(raw, native_handoff(fixture, handoff), str(uuid4()), reader=structure_only)
    table, = prepared.model["tables"]
    assert table["pages"] == []
    assert [(c["r"], c["c"], c["text_raw"]) for c in table["cells"]] == [
        (0, 0, "Év"), (0, 1, "Összeg EUR"), (1, 0, "2025"), (1, 1, "1 234,50")]
    proofs = list(prepared.source_map["cells"].values())
    assert replay_many(raw, proofs) == [c["text_raw"] for c in table["cells"]]
    assert all(p["selector"]["selector_type"] == "office_paragraph" for p in proofs)
    assert all(c["bbox"] is None and c["bbox_norm"] is None for c in table["cells"])
    assert all(c["value_num"] is None for c in table["cells"])


def test_docx_compound_cell_replays_paragraph_join_without_invented_selector(handoff):
    from zipfile import ZipFile
    from railway_engine.documents.native.preparation import prepare_native
    from railway_engine.documents.native.sources import replay
    fixture = next(f for f in inputs() if f["format"] == "docx")
    with ZipFile(FIXTURES / fixture["path"]) as archive:
        xml = archive.read("word/document.xml").replace(
            b"<w:t>1 234,50</w:t></w:r></w:p>",
            b"<w:t>1 234,50</w:t></w:r></w:p><w:p><w:r><w:t>EUR</w:t></w:r></w:p>")
    raw = changed_package(fixture["path"], {"word/document.xml": xml})
    from hashlib import sha256
    request = dict(native_handoff(fixture, handoff), artifact_sha256=sha256(raw).hexdigest())
    prepared = prepare_native(raw, request, str(uuid4()), reader=structure_only)
    proof = prepared.source_map["cells"]["table:0:1:1"]
    assert proof["selector"] is None
    assert proof["join"] == "\n"
    assert len(proof["parts"]) == 2
    assert replay(raw, proof) == "1 234,50\nEUR"
    bad = deepcopy(proof)
    bad["parts"].reverse()
    with pytest.raises(ValueError, match="native_.*mismatch"):
        replay(raw, bad)


def test_html_grid_spans_empty_cells_and_explicit_headers(handoff):
    from hashlib import sha256
    from railway_engine.documents.native.preparation import prepare_native
    from railway_engine.documents.native.sources import replay_many
    raw = '<html><body><table><tr><th rowspan="2">Év</th><th colspan="2">EUR</th></tr><tr><th>A</th><th>B</th></tr><tr><td>2025</td><td>12,50</td><td></td></tr></table></body></html>'.encode()
    request = dict(handoff, artifact_sha256=sha256(raw).hexdigest(), media_type="text/html", pages=None)
    prepared = prepare_native(raw, request, str(uuid4()), reader=structure_only)
    table, = prepared.model["tables"]
    assert [(c["r"], c["c"], c["rowspan"], c["colspan"]) for c in table["cells"]] == [
        (0,0,2,1), (0,1,1,2), (1,1,1,1), (1,2,1,1), (2,0,1,1), (2,1,1,1), (2,2,1,1)]
    assert [c["is_header"] for c in table["cells"]] == [True]*4 + [False]*3
    assert replay_many(raw, list(prepared.source_map["cells"].values())) == ["Év", "EUR", "A", "B", "2025", "12,50", ""]


def test_markdown_pipe_cells_quote_literal_source_subspans(handoff):
    from railway_engine.documents.native.preparation import prepare_native
    from railway_engine.documents.native.sources import replay_many
    fixture = next(f for f in inputs() if f["format"] == "md")
    raw = (FIXTURES / fixture["path"]).read_bytes()
    prepared = prepare_native(raw, native_handoff(fixture, handoff), str(uuid4()), reader=structure_only)
    table, = prepared.model["tables"]
    assert [c["text_raw"] for c in table["cells"]] == ["Év", "Összeg EUR", "2025", "1 234,50"]
    proofs = list(prepared.source_map["cells"].values())
    assert replay_many(raw, proofs) == [c["text_raw"] for c in table["cells"]]
    assert all(p["selector"]["selector_type"] == "text_span" for p in proofs)
    assert all(c["is_header"] for c in table["cells"][:2])


@pytest.mark.parametrize("format", ["odt", "odp"])
def test_odf_table_replays_original_content_xml(format, handoff):
    from hashlib import sha256
    from zipfile import ZipFile
    from railway_engine.documents.native.preparation import prepare_native
    from railway_engine.documents.native.sources import replay_many
    fixture = next(f for f in inputs() if f["format"] == format)
    with ZipFile(FIXTURES / fixture["path"]) as archive:
        xml = archive.read("content.xml")
    table = '<table:table table:name="Budget"><table:table-row><table:table-cell><text:p>2025</text:p></table:table-cell><table:table-cell><text:p>12,50</text:p></table:table-cell><table:table-cell><text:p/></table:table-cell></table:table-row></table:table>'.encode()
    close = b"</office:text>" if format == "odt" else b"</office:presentation>"
    # Preserve the ODF-required first, uncompressed mimetype member.
    from io import BytesIO
    output = BytesIO()
    with ZipFile(FIXTURES / fixture["path"]) as archive, ZipFile(output, "w") as target:
        for item in archive.infolist():
            target.writestr(item, xml.replace(close, table + close) if item.filename == "content.xml" else archive.read(item.filename))
    raw = output.getvalue()
    request = dict(native_handoff(fixture, handoff), artifact_sha256=sha256(raw).hexdigest())
    prepared = prepare_native(raw, request, str(uuid4()), reader=structure_only)
    grid, = prepared.model["tables"]
    assert [c["text_raw"] for c in grid["cells"]] == ["2025", "12,50", ""]
    proofs = list(prepared.source_map["cells"].values())
    assert replay_many(raw, proofs) == ["2025", "12,50", ""]
    assert all(p["parts"][0]["member"] == "content.xml" for p in proofs)


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_markdown_fenced_code_is_not_a_statistical_grid(fence):
    from railway_engine.documents.native.sources import extract_source
    raw = (fence + "\n| A | B |\n| --- | --- |\n| 1 | 2 |\n" + fence + "\n").encode()
    assert extract_source(raw, "text/markdown")["tables"] == []


@pytest.mark.parametrize("markup,reason", [
    ('<table><tr><td rowspan="0">X</td></tr></table>', "native_table_span_limit"),
    ('<table><tr><td rowspan="2">X</td></tr></table>', "native_table_span_outside_grid"),
    ('<table><tr><td><table><tr><td>X</td></tr></table></td></tr></table>', "native_nested_table_unqualified"),
])
def test_complex_or_invalid_grids_refuse_instead_of_inventing_cells(markup, reason):
    from railway_engine.documents.native.sources import extract_source
    with pytest.raises(ValueError, match=reason):
        extract_source(("<html><body>" + markup + "</body></html>").encode(), "text/html")
