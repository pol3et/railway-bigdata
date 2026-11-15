from copy import deepcopy
from time import monotonic
import pytest
from tests.engine.Q.conftest import synthetic_pdf


def test_gold_region_used_for_plain_cell_and_no_gold_text_leak():
    from railway_engine.evaluation.documents.readers import TextLayerReader

    data = synthetic_pdf("123")
    gold = dict(
        page_no=1,
        language="en",
        cells=[
            dict(
                table_id="t",
                r=1,
                c=1,
                bbox_norm=[0.17, 0.04, 0.3, 0.08],
                text="999",
                value_num="999",
                unit="HUF",
            )
        ],
    )
    out = TextLayerReader().read(data, gold, deadline=monotonic() + 10)
    assert out["cells"][0]["text"] == "123"
    assert out["cells"][0]["value_num"] == "123"
    assert out["cells"][0]["unit"] != "HUF"
    gold["cells"][0]["bbox_norm"] = [0.19, 0.04, 0.2, 0.08]
    assert (
        TextLayerReader().read(data, gold, deadline=monotonic() + 10)["cells"][0][
            "value_num"
        ]
        is None
    )


def test_resource_limits_before_reading():
    from railway_engine.evaluation.documents.readers import TextLayerReader

    with pytest.raises(ValueError):
        TextLayerReader().read(
            b"x" * 100_000_001, dict(cells=[]), deadline=monotonic() + 10
        )
    with pytest.raises(ValueError):
        TextLayerReader().read(b"", dict(cells=[{}] * 10001), deadline=monotonic() + 10)
    with pytest.raises(TimeoutError):
        TextLayerReader().read(b"", dict(cells=[]), deadline=monotonic() - 1)


def test_structural_reader_never_receives_gold_boxes(tmp_path):
    import hashlib
    from railway_engine.evaluation.documents.runner import compare

    data = synthetic_pdf("123")
    path = tmp_path / "synthetic.pdf"
    path.write_bytes(data)

    class Reader:
        revision = "synthetic/1"

        def read(self, data, page, *, deadline):
            assert "cells" not in page and "regions" not in page
            return dict(cells=[], regions=[], status="failed")

    gold = dict(
        page_id="p",
        page_no=1,
        language="en",
        page_kind="table",
        artifact_sha256=hashlib.sha256(data).hexdigest(),
        human_confirmed=True,
        confirmed_by="human-fixture",
        confirmed_at="2026-11-16T00:00:00Z",
        cells=[],
        regions=[],
        reading_order=[],
    )
    report = compare(
        dict(pages=[dict(gold=gold, source_path=str(path))]),
        {"structural": Reader()},
        deadline=monotonic() + 3,
        cancel=lambda: False,
    )
    assert report["rows"][0]["failure"] is None


def test_word_cut_by_cropbox_is_not_a_complete_cell():
    import io
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import RectangleObject
    from railway_engine.evaluation.documents.readers import TextLayerReader

    pdf = PdfReader(io.BytesIO(synthetic_pdf("123")))
    pdf.pages[0].cropbox = RectangleObject([115, 0, 600, 800])
    writer = PdfWriter()
    writer.add_page(pdf.pages[0])
    stream = io.BytesIO()
    writer.write(stream)
    page = dict(
        page_no=1,
        language="en",
        cells=[dict(table_id="t", r=1, c=1, bbox_norm=[0, 0.04, 0.1, 0.08])],
    )
    out = TextLayerReader().read(stream.getvalue(), page, deadline=monotonic() + 10)
    assert out["cells"][0]["value_num"] is None


def test_model_revision_changes_when_local_weights_change(tmp_path):
    from railway_engine.evaluation.documents.readers import model_revision

    path = tmp_path / "weights.safetensors"
    path.write_bytes(b"synthetic weights")
    before = model_revision("docling/test", tmp_path)
    path.write_bytes(b"different weights")
    assert model_revision("docling/test", tmp_path) != before
    assert model_revision("docling/test", tmp_path) == model_revision(
        "docling/test", tmp_path
    )
