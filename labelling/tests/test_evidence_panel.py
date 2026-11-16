"""U20–U23: readable inert evidence; independent values; accumulated timing."""
import json
from pathlib import Path
from playwright.sync_api import expect
from labelling.build_pages import build_golden_page
from railway_engine.review import digest

ROOT=Path(__file__).resolve().parents[2]

def load(page,tmp_path,content):
    bundle=json.loads((ROOT/'tests/fixtures/EH/bundle.json').read_text())
    bundle['evidence'][0]['content']=json.dumps(content,ensure_ascii=False)
    bundle['corpus']['entries']=bundle['evidence']
    item=bundle['review_bundle']['items'][0];item['payload']['data']['corpus_sha256']=digest(bundle['corpus'])
    item['payload_sha256']=digest(item['payload'])
    bundle['review_bundle']['bundle_sha256']=digest({k:v for k,v in bundle['review_bundle'].items() if k!='bundle_sha256'})
    bundle['bundle_sha256']=digest({k:v for k,v in bundle.items() if k!='bundle_sha256'})
    page.goto(build_golden_page(tmp_path/'golden.html', bundle=bundle).as_uri())
    expect(page.locator('#case-position')).to_contain_text('Case 1 of 1')
    return bundle


def test_stats_row_values_and_flags_visible_without_preselecting(page,tmp_path):
    load(page,tmp_path,dict(series_id='00000000-0000-4000-8000-000000000009',period_key='2023',value_num='12.500000000001',unit_code='MIO_PKM',value_status='observed',cell_flags=['b'],series={'metric_id':'rail.passenger_km'}))
    card=page.locator('#evidence-list .card').first
    expect(card).to_contain_text('12.500000000001')
    expect(card).to_contain_text('million passenger-km')
    expect(card).to_contain_text('break in the series')
    page.locator('[data-option="q1:yes"]').click()
    option=page.locator('[data-option="pick:cell:0"]')
    expect(option).to_contain_text('12.500000000001')
    expect(option).to_have_attribute('aria-checked','false')
    expect(page.locator('[data-evidence]').first).not_to_be_checked()


def test_passage_html_unicode_is_inert_and_readable(page,tmp_path):
    text='Österreich 🚆 <img src=x onerror="window.compromised=true">'
    load(page,tmp_path,dict(text=text))
    expect(page.locator('[data-evidence-passage]')).to_have_text(text)
    assert page.locator('#evidence-list img').count()==0
    assert page.evaluate('window.compromised') is None
    expect(page.locator('#evidence-list')).to_contain_text('Source details are not embedded')


def test_money_meaning_and_missing_metadata_visible(page,tmp_path):
    load(page,tmp_path,dict(amount='123.45',amount_kind='contribution_as_reported',currency='EUR'))
    expect(page.locator('[data-evidence-fields]')).to_contain_text('contribution_as_reported')
    expect(page.locator('#evidence-list')).to_contain_text('123.45 euro (EUR)')
    expect(page.locator('#evidence-list')).to_contain_text('not embedded')


def test_timing_accumulates_across_navigation_and_resume(page,tmp_path):
    load(page,tmp_path,dict(text='Synthetic practice'))
    page.wait_for_timeout(80);page.locator('#next').click();page.wait_for_timeout(80)
    page.locator('#note').fill('Needs independent review');page.locator('#unsure').click()
    with page.expect_download() as d:page.locator('#save-resume').click()
    first=tmp_path/'resume.html';d.value.save_as(first)
    page.goto(first.as_uri())
    page.locator('#export-truth:not([disabled])').wait_for()
    state=json.loads(page.locator('#golden-state').text_content());item=next(iter(state['timings']))
    assert state['timings'][item]['active_ms']>=100
    assert state['timings'][item]['wall_ms']>=state['timings'][item]['active_ms']
    page.wait_for_timeout(80)
    with page.expect_download() as d:page.locator('#export-truth').click()
    returned=tmp_path/'returned.json';d.value.save_as(returned)
    value=json.loads(returned.read_text())
    assert value['truths']==[]
    assert value['labels']['sessions'][0]['labels'][0]['time_spent_ms']>=state['timings'][item]['active_ms']
