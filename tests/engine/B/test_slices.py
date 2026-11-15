import io
from pathlib import Path
import pytest
from pypdf import PdfWriter
from railway_engine.acquisition.projects import feeds, notices, seeds


def test_current_notice_scope_and_money_kind():
    xml = Path('tests/fixtures/B/notice.xml').read_bytes()
    rows = list(notices.parse_notice(xml, 'a'*64, '10000000-0000-4000-8000-000000000002'))
    flow = next(r.payload for r in rows if r.table == 'fact.money_flow')
    assert flow['kind'] == 'award_value'
    assert flow['amount'] == '106997040.09'
    assert flow['qualifiers']['grain'] == 'contract'
    assert flow['project_id'] is None
    assert not list(notices.parse_notice(xml.replace(b'Koralmbahn', b'Unrelated road'), 'a'*64, '10000000-0000-4000-8000-000000000002'))
    with pytest.raises(notices.UnsupportedNotice):
        list(notices.parse_notice(b'<TED_EXPORT><FORM_SECTION>B0106-01</FORM_SECTION></TED_EXPORT>', 'a'*64, '10000000-0000-4000-8000-000000000002'))


def test_feed_poll_no_model_call():
    xml = b'''<rss><channel><item><title>Koralmbahn opens</title><link>https://example.org/a?utm_source=rss</link><pubDate>Fri, 13 Nov 2026 12:00:00 GMT</pubDate></item><item><title>Other sport</title><link>https://example.org/b</link></item></channel></rss>'''
    result = feeds.candidates(xml, feed_url='https://example.org/rss', keywords=['bahn'], window={'from':'2026-11-13T00:00:00Z','to':'2026-11-14T00:00:00Z'})
    assert len(result) == 1
    assert result[0]['url'] == 'https://example.org/a'
    assert result[0]['origin'] == 'registry_candidate'
    assert 'model' not in feeds.__dict__


def test_document_manifest_has_required_mix():
    documents = seeds.load('config/sources/documents.yaml')
    assert len(documents) == 10
    assert sum(x['expected_media'] == 'application/pdf' for x in documents) == 8
    assert sum(x['expected_media'] == 'text/html' for x in documents) == 2
    assert {x['kind'] for x in documents} == {'audit','grant_fiche','annual_report','periodic_report','scan','corridor_plan','press'}
    assert sum(x['kind']=='audit' for x in documents)==3
    assert all(x['retention']=='original_bytes' for x in documents)
    assert all(x['display']==('excerpt' if x['kind']=='press' else 'full') for x in documents)
    assert all(x['url'].startswith('https://') and x['acceptance'] for x in documents)


def test_scanned_document_has_no_text_layer():
    # Synthetic blank pages cannot pass the usable-scan predicate.
    writer = PdfWriter(); writer.add_blank_page(width=200,height=300)
    buf=io.BytesIO(); writer.write(buf)
    result=seeds.inspect_pdf(buf.getvalue())
    assert result['text_pages'] == 0
    assert result['scan_accepted'] is False


def test_notice_and_feed_reject_entities():
    for parse in (lambda b: feeds.candidates(b,feed_url='https://example.org/rss',keywords=['bahn'],window=None),lambda b: list(notices.parse_notice(b,'a'*64,'10000000-0000-4000-8000-000000000002'))):
        with pytest.raises(ValueError): parse(b'<!DOCTYPE x [<!ENTITY x "bad">]><x>&x;</x>')
