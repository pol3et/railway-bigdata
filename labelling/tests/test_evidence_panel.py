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
    path=tmp_path/'bundle.json';path.write_text(json.dumps(bundle))
    page.goto(build_golden_page(tmp_path/'golden.html').as_uri());page.locator('#bundle-file').set_input_files(path)
    expect(page.locator('#progress')).to_contain_text('case 1')
    return bundle


def test_stats_table_and_identifier_button_leave_values_blank(page,tmp_path):
    load(page,tmp_path,dict(series_id='series-hu',period_key='2023',value_num='12.500000000001',unit_code='MIO_PKM',value_status='observed',cell_flags=['break'],series={'metric_id':'rail.passenger_km'}))
    page.locator('#evidence-list summary').first.click()
    expect(page.locator('[data-evidence-table]')).to_contain_text('12.500000000001')
    expect(page.locator('[data-evidence-table]')).to_contain_text('MIO_PKM')
    expect(page.locator('[data-evidence-table]')).to_contain_text('break')
    page.get_by_role('button',name='Use source identifiers').click()
    expect(page.locator('[data-field=subject_id]')).to_have_value('series-hu')
    expect(page.locator('[data-field=value]')).to_have_value('')
    expect(page.locator('[data-field=tolerance]')).to_have_value('')


def test_passage_html_unicode_is_inert_and_readable(page,tmp_path):
    text='Österreich 🚆 <img src=x onerror="window.compromised=true">'
    load(page,tmp_path,dict(text=text))
    page.locator('#evidence-list summary').first.click()
    expect(page.locator('[data-evidence-passage]')).to_have_text(text)
    assert page.locator('#evidence-list img').count()==0
    assert page.evaluate('window.compromised') is None
    expect(page.locator('#evidence-list')).to_contain_text('Source identity')


def test_money_meaning_and_missing_metadata_visible(page,tmp_path):
    load(page,tmp_path,dict(amount='123.45',amount_kind='contribution_as_reported',currency='EUR'))
    page.locator('#evidence-list summary').first.click()
    expect(page.locator('[data-evidence-fields]')).to_contain_text('contribution_as_reported')
    expect(page.locator('#evidence-list')).to_contain_text('Unavailable')


def test_timing_accumulates_across_navigation_and_resume(page,tmp_path):
    load(page,tmp_path,dict(text='Synthetic practice'))
    page.wait_for_timeout(80);page.locator('#next').click();page.wait_for_timeout(80)
    page.locator('#note').fill('Needs independent review');page.locator('#unsure').click()
    with page.expect_download() as d:page.locator('#save-resume').click()
    first=tmp_path/'resume.json';d.value.save_as(first)
    state=json.loads(first.read_text())['state'];item=next(iter(state['timings']))
    assert state['timings'][item]['active_ms']>=100
    assert state['timings'][item]['wall_ms']>=state['timings'][item]['active_ms']
    page.reload();page.locator('#bundle-file').set_input_files(first)
    page.wait_for_timeout(80)
    with page.expect_download() as d:page.locator('#export-truth').click()
    returned=tmp_path/'returned.json';d.value.save_as(returned)
    value=json.loads(returned.read_text())
    assert value['truths']==[]
    assert value['labels']['sessions'][0]['labels'][0]['time_spent_ms']>=state['timings'][item]['active_ms']
