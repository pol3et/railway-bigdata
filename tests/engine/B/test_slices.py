import io
from pathlib import Path

import pytest
from pypdf import PdfWriter

from railway_engine.acquisition.projects import feeds, notices, seeds


def test_current_notice_scope_and_money_kind():
    xml = Path("tests/fixtures/B/notice.xml").read_bytes()
    rows = list(
        notices.parse_notice(xml, "a" * 64, "10000000-0000-4000-8000-000000000002")
    )
    flow = next(r.payload for r in rows if r.table == "fact.money_flow")
    assert flow["kind"] == "award_value"
    assert flow["amount"] == "106997040.09"
    assert flow["qualifiers"]["grain"] == "contract"
    assert flow["project_id"] is None
    assert not list(
        notices.parse_notice(
            xml.replace(b"Koralmbahn", b"Unrelated road"),
            "a" * 64,
            "10000000-0000-4000-8000-000000000002",
        )
    )
    with pytest.raises(notices.UnsupportedNotice):
        list(
            notices.parse_notice(
                b"<TED_EXPORT><FORM_SECTION>B0106-01</FORM_SECTION></TED_EXPORT>",
                "a" * 64,
                "10000000-0000-4000-8000-000000000002",
            )
        )


def test_feed_poll_no_model_call():
    xml = b"""<rss><channel><item><title>Koralmbahn opens</title><link>https://example.org/a?utm_source=rss</link><pubDate>Fri, 13 Nov 2026 12:00:00 GMT</pubDate></item><item><title>Other sport</title><link>https://example.org/b</link></item></channel></rss>"""
    result = feeds.candidates(
        xml,
        feed_url="https://example.org/rss",
        keywords=["bahn"],
        window={"from": "2026-11-13T00:00:00Z", "to": "2026-11-14T00:00:00Z"},
    )
    assert len(result) == 1
    assert result[0]["url"] == "https://example.org/a"
    assert result[0]["origin"] == "registry_candidate"
    assert "model" not in feeds.__dict__


def test_document_manifest_has_required_mix():
    documents = seeds.load("config/sources/documents.yaml")
    assert len(documents) == 10
    assert sum(x["expected_media"] == "application/pdf" for x in documents) == 8
    assert sum(x["expected_media"] == "text/html" for x in documents) == 2
    assert {x["kind"] for x in documents} == {
        "audit",
        "grant_fiche",
        "annual_report",
        "periodic_report",
        "scan",
        "corridor_plan",
        "press",
    }
    assert sum(x["kind"] == "audit" for x in documents) == 3
    assert all(x["retention"] == "original_bytes" for x in documents)
    assert all(
        x["display"] == ("excerpt" if x["kind"] == "press" else "full")
        for x in documents
    )
    assert all(x["url"].startswith("https://") and x["acceptance"] for x in documents)


def test_scanned_document_has_no_text_layer():
    # Synthetic blank pages cannot pass the usable-scan predicate.
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=300)
    buf = io.BytesIO()
    writer.write(buf)
    result = seeds.inspect_pdf(buf.getvalue())
    assert result["text_pages"] == 0
    assert result["scan_accepted"] is False


def test_notice_and_feed_reject_entities():
    for parse in (
        lambda b: feeds.candidates(
            b, feed_url="https://example.org/rss", keywords=["bahn"], window=None
        ),
        lambda b: list(
            notices.parse_notice(b, "a" * 64, "10000000-0000-4000-8000-000000000002")
        ),
    ):
        with pytest.raises(ValueError):
            parse(b'<!DOCTYPE x [<!ENTITY x "bad">]><x>&x;</x>')


def test_procurement_search_empty_and_scope():
    assert notices.search_page({"notices": [], "totalNoticeCount": 0}, page=1) == (
        [],
        False,
    )
    with pytest.raises(ValueError):
        notices.search_page({"error": "bad query"}, page=1)
    links, more = notices.search_page(
        {
            "notices": [{"publication-number": "123456-2025", "notice-subtype": "29"}],
            "totalNoticeCount": 1,
        },
        page=1,
    )
    assert links[0]["url"] == "https://ted.europa.eu/en/notice/123456-2025/xml"
    assert more is False
    with pytest.raises(ValueError):
        notices.search_page(
            {"notices": [{"publication-number": "../../x"}], "totalNoticeCount": 1},
            page=1,
        )


def test_notice_records_validate_contract():
    from railway_engine.acquisition.projects.contracts import validate

    for row in notices.parse_notice(
        Path("tests/fixtures/B/notice.xml").read_bytes(),
        "a" * 64,
        "10000000-0000-4000-8000-000000000002",
    ):
        validate(
            "schema/acquisition.schema.json#/$defs/Record",
            row.wire(
                {
                    "reading_id": "10000000-0000-4000-8000-000000000003",
                    "evidence_id": "10000000-0000-4000-8000-000000000004",
                    "known_from": "2026-11-15T00:00:00Z",
                    "recorded_at": "2026-11-15T00:00:01Z",
                }
            ),
        )


def test_search_filters_legacy_before_fetching_xml():
    refs, more = notices.search_page(
        {
            "notices": [
                {"publication-number": "1-2023", "notice-subtype": None},
                {"publication-number": "2-2024", "notice-subtype": "29"},
            ],
            "totalNoticeCount": 2,
        },
        page=1,
    )
    assert [r["item_key"] for r in refs] == ["2-2024"]
    assert more is False


def test_timed_out_search_is_not_complete_or_empty():
    with pytest.raises(ValueError):
        notices.search_page(
            {"notices": [], "totalNoticeCount": 0, "timedOut": True}, page=1
        )


def test_xml_entity_rejection_also_covers_utf16():
    with pytest.raises(ValueError):
        feeds.xml_root('<!DOCTYPE x [<!ENTITY x "bad">]><x>&x;</x>'.encode("utf-16"))


def test_notice_selector_resolves_without_urn_namespace_map():
    for row in notices.parse_notice(
        Path("tests/fixtures/B/notice.xml").read_bytes(),
        "a" * 64,
        "10000000-0000-4000-8000-000000000002",
    ):
        assert "cbc:" not in row.locator["path"] and "cac:" not in row.locator["path"]
        assert row.locator["path"].startswith("/*[")


def test_tiny_image_is_not_a_usable_scan():
    from pypdf.generic import (
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
        NumberObject,
    )

    w = PdfWriter()
    page = w.add_blank_page(width=200, height=300)
    image = DecodedStreamObject()
    image.set_data(b"\x00")
    image.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(1),
            NameObject("/Height"): NumberObject(1),
            NameObject("/ColorSpace"): NameObject("/DeviceGray"),
            NameObject("/BitsPerComponent"): NumberObject(8),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/XObject"): DictionaryObject(
                {NameObject("/Im0"): w._add_object(image)}
            )
        }
    )
    content = DecodedStreamObject()
    content.set_data(b"q 200 0 0 300 0 0 cm /Im0 Do Q")
    page[NameObject("/Contents")] = w._add_object(content)
    out = io.BytesIO()
    w.write(out)
    assert seeds.inspect_pdf(out.getvalue())["scan_accepted"] is False


def test_notice_publication_identifier_is_typed():
    xml = (
        Path("tests/fixtures/B/notice.xml")
        .read_bytes()
        .replace(
            b"</ContractAwardNotice>",
            b'<pub:Publication xmlns:pub="http://data.europa.eu/p27/eforms-ubl-extension-basic-components/1"><pub:NoticePublicationID>123456-2025</pub:NoticePublicationID></pub:Publication></ContractAwardNotice>',
        )
    )
    ids = [
        r.payload
        for r in notices.parse_notice(
            xml, "a" * 64, "10000000-0000-4000-8000-000000000002"
        )
        if r.table == "entity.entity_identifier"
    ]
    assert any(
        x["scheme"] == "publication_number" and x["value"] == "123456-2025" for x in ids
    )
