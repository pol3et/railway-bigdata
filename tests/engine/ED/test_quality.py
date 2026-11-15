from copy import deepcopy
import importlib

import pytest

from railway_engine.documents.tables.normalize import TableNormalizer, verdict_eligible


@pytest.mark.parametrize(
    "flag",
    [
        "unit_unknown",
        "unit_conflict",
        "header_unresolved",
        "year_unresolved",
        "total_mismatch",
        "future_unknown",
    ],
)
def test_critical_flags_cannot_support_verdict(flag):
    assert not verdict_eligible(
        "text_layer_verified", "accepted", "original_bytes", flags=[flag]
    )


def test_flags_required_and_information_retained():
    with pytest.raises(TypeError):
        verdict_eligible("native_verified", "accepted", "original_bytes")
    assert verdict_eligible(
        "native_verified", "accepted_with_flags", "original_bytes", flags=["revised"]
    )
    assert not verdict_eligible("native_verified", "accepted", "excerpt_only", flags=[])
    assert not verdict_eligible(
        "native_verified", "new_status", "original_bytes", flags=[]
    )
    assert not verdict_eligible(
        "native_verified", "accepted", "original_bytes", flags=None
    )


def test_null_and_year_provenance_fail_closed():
    quality = importlib.import_module("railway_engine.documents.tables.quality")
    cell = dict(value_num=None, strength="native_verified", flags=[])
    assert not quality.numeric_quality(cell, "accepted", "original_bytes")[
        "verified_numeric"
    ]
    cell.update(value_num="3", flags=["year_not_applicable"])
    assert not quality.numeric_quality(cell, "accepted", "original_bytes")[
        "verified_numeric"
    ]
    for provenance in ("human", "source_policy", "reader"):
        cell["year_provenance"] = provenance
        result = quality.numeric_quality(cell, "accepted", "original_bytes")
        assert not result["verified_numeric"]
        assert not result["verdict_eligible"]
        assert result["effective_strength"] == "text_layer_unchecked"
        assert result["critical_flags"] == ["year_not_applicable"]


@pytest.mark.parametrize("language", ["de", "hu", "en"])
def test_normal_qualification_and_late_arithmetic(make_draft, language):
    draft = make_draft([["Railway", "2025"], ["A", "10"], ["B", "20"], ["Total", "40"]])
    normalizer = TableNormalizer()
    normalizer._words = lambda _: {
        1: [(c["text_raw"], c["bbox"]) for c in draft["tables"][0]["cells"]]
    }
    result = normalizer.normalize_tables(
        draft,
        dict(locale=language, publisher_family="generic", symbol_policy_version="1"),
    )
    cells = result["tables"][0]["cells"]
    assert cells[3]["strength"] == "text_layer_verified"
    total = cells[-1]
    assert "total_mismatch" in total["flags"]
    assert total["strength"] == "text_layer_unchecked"
    assert any(
        c["code"] == "numeric_quality_v1" and c["status"] == "pass"
        for c in result["checks"]
    )
    assert draft["tables"][0]["cells"][-1]["strength"] == "text_layer_unchecked"


@pytest.mark.parametrize(
    "title,header,row,flag",
    [
        ("unknown", "2025", "Rail", "unit_unknown"),
        ("EUR", "cost", "Rail", "year_unresolved"),
        ("EUR", "2025", "", "header_unresolved"),
        ("EUR", "2025 USD", "Rail", "unit_conflict"),
    ],
)
def test_associations_qualify_after_grounding(make_draft, title, header, row, flag):
    draft = make_draft([["", header], [row, "10"]], title=title)
    normalizer = TableNormalizer()
    normalizer._words = lambda _: {
        1: [(c["text_raw"], c["bbox"]) for c in draft["tables"][0]["cells"]]
    }
    result = normalizer.normalize_tables(
        draft, dict(locale="en", publisher_family="generic", symbol_policy_version="1")
    )
    cell = result["cells"][-1]
    assert flag in cell["flags"]
    assert cell["strength"] == "text_layer_unchecked"


def test_policy_changes_parse_and_table_job_identity(monkeypatch):
    quality = importlib.import_module("railway_engine.documents.tables.quality")
    from railway_engine.documents.parse.jobs import processor_manifests
    from railway_engine.documents.tables.jobs import config_digest

    old = processor_manifests()[0]["idempotency_template"], config_digest({})
    monkeypatch.setattr(quality, "policy_digest", lambda: "f" * 64)
    new = processor_manifests()[0]["idempotency_template"], config_digest({})
    assert all(a != b for a, b in zip(old, new))


def test_table_numeric_quote_is_attributed_without_cell_binding():
    from tests.engine.N.test_checks import check, extraction

    text = "Die Testbahn kostet 12 EUR."
    value = extraction(
        text,
        kind="report_of_fact",
        date_raw=None,
        date_interval=None,
        value_raw="12 EUR",
        value="12",
        unit="EUR",
        currency="EUR",
        property="total_cost",
    )
    result = check(text, value, kind="table")
    assert result["verification"] == "quote_verified"
    assert not result["verdict_eligible"]


def test_fabricated_header_is_not_grounded_by_correct_digits(make_draft):
    draft = make_draft([["Rail", "2025 EUR"], ["West", "12"]])
    normalizer = TableNormalizer()
    words = [(c["text_raw"], c["bbox"]) for c in draft["tables"][0]["cells"]]
    draft["tables"][0]["cells"][1]["text_raw"] = "2024 EUR"
    normalizer._words = lambda _: {1: words}
    result = normalizer.normalize_tables(
        draft, dict(locale="en", publisher_family="generic", symbol_policy_version="1")
    )
    assert result["cells"][-1]["strength"] == "text_layer_unchecked"
    assert "header_unresolved" in result["cells"][-1]["flags"]
