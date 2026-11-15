"""Explicit synthetic source text; no live-corpus or model accuracy claims."""

from copy import deepcopy

import pytest


def extraction(quote, **updates):
    value = {
        "block_id": "b1",
        "quote": quote,
        "kind": "plan",
        "subject_text": "Test railway",
        "property": "opening_date",
        "property_label": None,
        "value_raw": None,
        "value": None,
        "unit": None,
        "currency": None,
        "date_raw": "Dezember 2025",
        "date_interval": {
            "start": "2025-12-01",
            "end": "2026-01-01",
            "precision": "month",
        },
        "determination": "planned",
        "speaker_text": None,
        "reporting_chain": [],
        "condition_text": None,
        "polarity": "affirm",
        "as_of_raw": None,
    }
    return dict(value, **updates)


def block(text, **updates):
    return dict(
        {
            "block_id": "b1",
            "text": text,
            "lang": "de",
            "strength": "native_verified",
            "flags": [],
            "heading_path": [],
            "regions": [{"kind": "html", "xpath": "/html/body/article/p"}],
        },
        **updates,
    )


def check(text, value, **kwargs):
    from railway_engine.documents.news.claims import check_extraction

    return check_extraction(block(text, **kwargs), value)


def test_claim_quote_exact_after_defined_normalization():
    text = "Die „Test-\nbahn“ soll im Dezember\u00a0 2025 öffnen — sicher."
    value = extraction('Die "Testbahn" soll im Dezember 2025 öffnen - sicher.')
    result = check(text, value)
    assert result["verification"] == "quote_verified"
    assert result["quote_exact"] == text
    assert result["start"] == 0 and result["end"] == len(text)
    assert (
        check(
            "CAFÉ 2025",
            extraction(
                "CAFE\u0301 2025",
                date_raw="2025",
                date_interval={
                    "start": "2025-01-01",
                    "end": "2026-01-01",
                    "precision": "year",
                },
            ),
        )["quote_exact"]
        == "CAFÉ 2025"
    )


def test_ambiguous_quote_not_silently_located():
    text = "Die Bahn öffnet im Dezember 2025."
    assert check(text + " " + text, extraction(text))["reason"] == "ambiguous_quote"


def test_value_and_date_inside_quote():
    text = "Die Strecke soll im Dezember 2025 öffnen. Das Budget ist 1,2 Millionen EUR."
    good = extraction(
        text,
        value_raw="1,2 Millionen EUR",
        value="1200000",
        unit="EUR",
        currency="EUR",
        property="budget",
    )
    assert check(text, good)["verification"] == "quote_verified"
    assert check(text, dict(good, value="1.2"))["verification"] == "needs_review"
    assert (
        check(text, dict(good, quote=text.split(". ")[0] + "."))["verification"]
        == "needs_review"
    )
    assert (
        check(
            text,
            dict(
                good,
                date_interval={
                    "start": "2025-01-01",
                    "end": "2026-01-01",
                    "precision": "year",
                },
            ),
        )["verification"]
        == "needs_review"
    )


def test_changed_digit_rejected():
    text = "Die Strecke soll im Dezember 2025 öffnen."
    assert (
        check(text, extraction(text.replace("2025", "2026")))["verification"]
        == "rejected"
    )
    assert check(text, extraction(text.lower()))["verification"] == "rejected"


def test_condition_not_lost():
    text = "The railway will open in December 2025 if signalling approval arrives."
    value = extraction(text.split(" if ")[0], date_raw="December 2025")
    result = check(text, value, lang="en")
    assert result["verification"] == "needs_review"
    assert "if signalling approval arrives" in result["condition_text"]
    fixed = dict(value, quote=text, condition_text="if signalling approval arrives")
    assert check(text, fixed, lang="en")["verification"] == "quote_verified"


@pytest.mark.parametrize("strength", ["ocr_read", "model_read", "text_layer_unchecked"])
def test_quote_match_never_upgrades_source_strength(strength):
    text = "Die Strecke soll im Dezember 2025 öffnen."
    result = check(text, extraction(text), strength=strength)
    assert result["verification"] == "quote_verified"
    assert result["strength"] == strength
    assert result["verdict_eligible"] is False


def test_generated_text_is_not_a_claim_source():
    text = "Die Strecke soll im Dezember 2025 öffnen."
    assert (
        check(text, extraction(text), strength="generated")["verification"]
        == "rejected"
    )


@pytest.mark.parametrize(
    "raw,language,expected",
    [
        ("1.234,50 EUR", "de", ("1234.50", "EUR", "EUR")),
        ("1 234,5 millió HUF", "hu", ("1234500000.0", "HUF", "HUF")),
        ("1,234.50 million EUR", "en", ("1234500000.00", "EUR", "EUR")),
        ("32,8 km", "de", ("32.8", "km", None)),
    ],
)
def test_exact_locale_values(raw, language, expected):
    from railway_engine.documents.news.claims import parse_value

    assert parse_value(raw, language) == expected


@pytest.mark.parametrize(
    "raw,language,start,end,precision",
    [
        ("14. Dezember 2025", "de", "2025-12-14", "2025-12-15", "day"),
        ("2025. december 14.", "hu", "2025-12-14", "2025-12-15", "day"),
        ("December 2025", "en", "2025-12-01", "2026-01-01", "month"),
        ("2025-12-14", "en", "2025-12-14", "2025-12-15", "day"),
    ],
)
def test_dates_have_explicit_precision(raw, language, start, end, precision):
    from railway_engine.documents.news.claims import parse_date

    assert parse_date(raw, language) == {
        "start": start,
        "end": end,
        "precision": precision,
    }


def test_closed_output_rejects_extra_tool_fields():
    from pydantic import ValidationError

    from railway_engine.documents.news.claims import Extraction

    value = deepcopy(extraction("x"))
    value["tool_call"] = {"name": "fetch"}
    with pytest.raises(ValidationError):
        Extraction.model_validate(value)


def test_raw_number_is_a_complete_token_not_a_substring():
    result = check(
        "The budget is 120 EUR.",
        extraction(
            "The budget is 120 EUR.",
            property="budget",
            value_raw="20 EUR",
            value="20",
            unit="EUR",
            currency="EUR",
            date_raw=None,
            date_interval=None,
        ),
        lang="en",
    )
    assert result["verification"] == "needs_review"


def test_date_cannot_be_cropped_out_of_a_more_precise_date():
    text = "The railway opened on 14 December 2025."
    result = check(
        text,
        extraction(
            text,
            kind="report_of_fact",
            determination="actual",
            date_raw="December 2025",
        ),
        lang="en",
    )
    assert result["verification"] == "needs_review"


def test_missing_half_of_condition_is_flagged():
    text = "The railway will open in December 2025 if approval arrives and testing succeeds."
    result = check(
        text,
        extraction(
            text, date_raw="December 2025", condition_text="if approval arrives"
        ),
        lang="en",
    )
    assert result["verification"] == "needs_review"
    assert result["condition_text"] == "if approval arrives and testing succeeds"


def test_value_only_quote_is_not_a_supported_clause():
    result = check(
        "The railway will open in December 2025.",
        extraction("December 2025", date_raw="December 2025"),
        lang="en",
    )
    assert result["verification"] == "needs_review"


def test_needs_review_page_cannot_support_a_verdict():
    text = "Die Strecke soll im Dezember 2025 öffnen."
    result = check(text, extraction(text), page_status="needs_review")
    assert result["verification"] == "quote_verified"
    assert result["verdict_eligible"] is False


def test_original_quote_length_remains_bounded():
    text = "Die Strecke soll im Dezember" + " " * 500 + "2025 öffnen."
    result = check(text, extraction("Die Strecke soll im Dezember 2025 öffnen."))
    assert result["verification"] == "rejected"


def test_large_decimal_scale_does_not_round_at_context_precision():
    from railway_engine.documents.news.claims import parse_value

    assert (
        parse_value("123456789012345678901234567890.123 million EUR", "en")[0]
        == "123456789012345678901234567890123000.000"
    )
