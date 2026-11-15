import copy
from decimal import Decimal

import pytest

from railway_engine.documents.parse.contracts import validate


def normalize(draft, locale="de", publisher="german_official"):
    from railway_engine.documents.tables import normalize_tables

    return normalize_tables(
        draft,
        {"locale": locale, "publisher_family": publisher, "symbol_policy_version": "1"},
    )


def values(result):
    return [c for c in result["cells"] if not c["is_header"]]


@pytest.mark.parametrize(
    "locale,printed,expected",
    [
        ("de", "1.234,50", "1234.50"),
        ("hu", "1\u202f234,50", "1234.50"),
        ("hu", "1\u00a0234,5", "1234.5"),
        ("en", "1,234.50", "1234.50"),
        ("en", "−12.50", "-12.50"),
        ("de", "999.999.999.999.999,99", "999999999999999.99"),
    ],
)
def test_german_hungarian_english_numbers(make_draft, locale, printed, expected):
    result = normalize(make_draft([["Item", "Value"], ["A", printed]]), locale)
    assert values(result)[0]["value_num"] == expected
    validate("internal-ports", result, "NormalizedTables")


@pytest.mark.parametrize("publisher", ["german_official", "hungarian_official"])
def test_dash_means_zero_for_known_legends(make_draft, publisher):
    value = values(
        normalize(make_draft([["Item", "Value"], ["A", "–"]]), publisher=publisher)
    )[0]
    assert value["value_num"] == "0"
    assert value["publisher_status"] == "observed"
    assert "symbol_zero" in value["flags"]
    unknown = values(
        normalize(make_draft([["Item", "Value"], ["A", "–"]]), publisher="unknown")
    )[0]
    assert unknown["value_num"] is None and "symbol_unresolved" in unknown["flags"]


def test_ellipsis_uses_publisher_rule(make_draft):
    for publisher, reason in [
        ("german_official", "not_yet_published"),
        ("hungarian_official", "suppressed"),
    ]:
        value = values(
            normalize(
                make_draft([["Item", "Value"], ["A", "..."]]), publisher=publisher
            )
        )[0]
        assert value["value_num"] is None and value["missing_reason"] == reason


def test_every_cell_citable_and_boxed(make_draft):
    draft = make_draft([["Item", "Value"], ["A", "12,5"], ["B", "..."]])
    original = copy.deepcopy(draft)
    result = normalize(draft)
    assert draft == original
    assert len(result["evidence_selectors"]) == 2
    for cell, selector in zip(
        values(result), result["evidence_selectors"], strict=True
    ):
        assert selector["text_raw"] == cell["text_raw"]
        assert (
            selector["bbox"] == cell["bbox"]
            and selector["bbox_norm"] == cell["bbox_norm"]
        )
        assert selector["reading_id"] == draft["parse"]["parse_run_id"]
        assert selector["document_key"] == draft["document_key"]
        assert cell["row_path"] and cell["col_path"]
        assert "grounding_unchecked" in cell["flags"]


def test_total_mismatch_flagged(make_draft):
    result = normalize(
        make_draft(
            [["Item", "Value"], ["A", "10,00"], ["B", "20,00"], ["Summe", "99,00"]]
        )
    )
    assert "total_mismatch" in values(result)[-1]["flags"]
    assert any(
        c["code"] == "total_mismatch" and c["status"] == "flag"
        for c in result["checks"]
    )
    rounded = normalize(
        make_draft([["Item", "Value"], ["A", "10,0"], ["B", "20,0"], ["Summe", "30,1"]])
    )
    assert "total_mismatch" not in values(rounded)[-1]["flags"]


def test_units_scale_precedence_and_exact_decimals(make_draft):
    result = normalize(
        make_draft([["Item", "EUR"], ["A", "12,50 %"], ["B", "2,5"]], "in Mio. EUR")
    )
    a, b = values(result)
    assert (a["unit"], a["scale"], a["unit_source"], a["value_num"]) == (
        "%",
        "1",
        "cell",
        "12.50",
    )
    assert (b["unit"], b["scale"], b["unit_source"], b["value_num"]) == (
        "EUR",
        "1",
        "column_header",
        "2.5",
    )
    scaled = values(
        normalize(
            make_draft([["Item", "Value"], ["A", "9007199254740993,01"]], "in Mio. EUR")
        )
    )[0]
    assert Decimal(scaled["value_num"]) == Decimal(9007199254740993010000)


def test_ambiguous_number_needs_column_context(make_draft):
    a = values(normalize(make_draft([["Item", "Value"], ["A", "1.234"]])))[0]
    assert a["value_num"] is None and "ambiguous_number" in a["flags"]
    b = values(
        normalize(make_draft([["Item", "Value"], ["A", "1.234"], ["B", "2.345,6"]]))
    )[0]
    assert b["value_num"] == "1234"


def test_percent_and_incomplete_totals_are_honest(make_draft):
    result = normalize(
        make_draft([["Item", "Share (%)"], ["A", "30,0"], ["B", "40,0"]])
    )
    assert any(c["code"] == "percent_mismatch" for c in result["checks"])
    result = normalize(
        make_draft([["Item", "Value"], ["A", "10"], ["B", "..."], ["Total", "10"]])
    )
    assert any(
        c["code"] == "total_incomplete" and c["status"] == "not_run"
        for c in result["checks"]
    )


def test_missing_boxes_and_bad_grid_fail_closed(make_draft):
    draft = make_draft([["Item", "Value"], ["A", "12"]])
    draft["tables"][0]["cells"][-1]["bbox"] = None
    draft["tables"][0]["cells"][-1]["bbox_norm"] = None
    result = normalize(draft)
    assert "bbox_unavailable" in values(result)[0]["flags"]
    assert values(result)[0]["strength"] == "text_layer_unchecked"
    draft["tables"][0]["cells"].append(copy.deepcopy(draft["tables"][0]["cells"][-1]))
    with pytest.raises(ValueError, match="overlapping"):
        normalize(draft)


def test_publisher_status_and_raw_text_preserved(make_draft):
    for printed, status, flag in [
        ("12,5 +", "provisional", None),
        ("12,5 R", "observed", "revised"),
    ]:
        value = values(
            normalize(
                make_draft([["Item", "Value"], ["A", printed]]),
                "hu",
                "hungarian_official",
            )
        )[0]
        assert value["text_raw"] == printed and value["publisher_status"] == status
        if flag:
            assert flag in value["flags"]
    value = values(normalize(make_draft([["Item", "Value"], ["A", "(12,5)"]])))[0]
    assert value["value_num"] == "12.5" and "low_reliability" in value["flags"]


def test_cell_scale_abbreviations_and_footnote_source(make_draft):
    value = values(normalize(make_draft([["Item", "Value"], ["A", "12 Mio. EUR"]])))[0]
    assert value["value_num"] == "12000000" and value["unit_source"] == "cell"
    draft = make_draft([["Item", "Value"], ["A", "12 [fn]"]], title=None)
    note = copy.deepcopy(draft["blocks"][0])
    note.update(block_id="fn", kind="footnote", text="in million EUR", table_id=None)
    draft["blocks"].append(note)
    draft["tables"][0]["cells"][-1]["footnote_refs"] = ["fn"]
    value = values(normalize(draft))[0]
    assert value["value_num"] == "12000000" and value["unit_source"] == "footnote"


def test_grounding_rejects_wrong_digits_and_boxes(make_draft):
    import hashlib
    import io

    import pdfplumber

    from railway_engine.documents.tables import TableNormalizer

    from .conftest import MemoryStorage, synthetic_pdf

    data = synthetic_pdf("12.50")
    draft = make_draft([["Item", "Value"], ["A", "12.50"]])
    draft["document_key"] = hashlib.sha256(data).hexdigest()
    draft["source"]["artifact_sha256"] = draft["document_key"]
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        word = pdf.pages[0].extract_words()[0]
    cell = draft["tables"][0]["cells"][-1]
    cell["bbox"] = [word["x0"], word["top"], word["x1"], word["bottom"]]
    normalizer = TableNormalizer(MemoryStorage(data), actor_context={})
    options = {
        "locale": "en",
        "publisher_family": "unknown",
        "symbol_policy_version": "1",
    }
    # Grounded digits alone do not resolve value/unit/year/row associations (K11).
    grounded = values(normalizer.normalize_tables(draft, options))[0]
    assert grounded["value_num"] == "12.50"
    assert "number_ungrounded" not in grounded["flags"]
    assert {"header_unresolved", "year_unresolved"} <= set(grounded["flags"])
    assert grounded["strength"] == "text_layer_unchecked"
    cell["flags"] = ["grounding_unchecked", "number_ungrounded", "total_mismatch"]
    fresh = values(normalizer.normalize_tables(draft, options))[0]
    assert not set(cell["flags"]) & set(fresh["flags"])
    cell["text_raw"] = "99.50"
    bad = values(normalizer.normalize_tables(draft, options))[0]
    assert (
        "number_ungrounded" in bad["flags"]
        and bad["strength"] == "text_layer_unchecked"
    )


def test_page_selection_preserves_other_tables(make_draft):
    from railway_engine.documents.tables import TableNormalizer
    from railway_engine.documents.tables.service import normalize_pages

    draft = make_draft([["Item", "EUR"], ["A", "12"]])
    second = copy.deepcopy(draft["tables"][0])
    second.update(table_id="other", pages=[2], block_id="other-block")
    second["cells"][-1].update(
        value_num="999", value_kind="number", publisher_status="observed"
    )
    draft["tables"].append(second)
    result = normalize_pages(
        draft,
        {
            "locale": "de",
            "publisher_family": "german_official",
            "symbol_policy_version": "1",
        },
        [1],
        TableNormalizer(),
    )
    assert result["tables"][1] == second
    assert result["cells"][-1]["value_num"] == "999"
    assert result["evidence_selectors"][-1]["page"] == 2


def test_grid_expansion_is_bounded(make_draft):
    draft = make_draft([["A", "B"]])
    draft["tables"][0]["cells"][0].update(c=0, colspan=25001)
    draft["tables"][0]["cells"][1].update(c=25001, colspan=25001)
    with pytest.raises(ValueError, match="grid limit"):
        normalize(draft)
