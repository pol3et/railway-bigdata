"""U8/U9/U23: typed independent truth, offline export/resume and inert source text."""
import json
from pathlib import Path
import pytest
from labelling.build_pages import build_golden_page

def issued():
    return json.loads((Path(__file__).resolve().parents[2]/'tests/fixtures/EH/bundle.json').read_text())

def test_embedded_bundle_loads_no_network(tmp_path, page):
    built=build_golden_page(tmp_path / "golden.html", bundle=issued())
    page.goto(built.as_uri())
    assert page.locator('#bundle-file').count()==0
    assert page.locator("#golden-title").inner_text()=="Railway question cases"
    page.locator('#export-truth:not([disabled])').wait_for()

def test_browser_hash_parity(tmp_path,page):
    from railway_engine.review import digest
    page.goto(build_golden_page(tmp_path / "golden.html", bundle=issued()).as_uri())
    value={"ű":"Österreich","small":0.00000001,"zero":-0.0,"array":[True,None]}
    assert page.evaluate("async v => goldenDigest(v)",value)==digest(value)

def test_answers_and_ticks_survive_backup_and_reload(tmp_path,page):
    page.goto(build_golden_page(tmp_path/'golden.html', bundle=issued()).as_uri())
    from playwright.sync_api import expect
    page.locator('[data-option="q1:partly"]').click()
    page.locator('[data-evidence]').first.check()
    page.locator('#note').fill('value, definition')
    with page.expect_download() as downloaded:page.locator('#save-resume').click()
    path=tmp_path/'resume.html';downloaded.value.save_as(path)
    page.goto(path.as_uri())
    expect(page.locator('#note')).to_have_value('value, definition')
    expect(page.locator('[data-option="q1:partly"]')).to_have_attribute('aria-checked','true')
    expect(page.locator('[data-evidence]').first).to_be_checked()
    page.locator('#note').fill('newer work after reopening backup')
    page.reload()
    expect(page.locator('#note')).to_have_value('newer work after reopening backup')

def test_duplicate_json_and_script_text_are_inert(tmp_path,page):
    from railway_engine.review import digest
    from copy import deepcopy
    root=Path(__file__).resolve().parents[2]
    bundle=json.loads((root/'tests/fixtures/EH/bundle.json').read_text())
    item=bundle['review_bundle']['items'][0]
    item['payload']['data']['question']='<script>window.compromised=true</script>'
    item['payload_sha256']=digest(item['payload'])
    bundle['review_bundle']['bundle_sha256']=digest({k:v for k,v in bundle['review_bundle'].items() if k!='bundle_sha256'})
    bundle['bundle_sha256']=digest({k:v for k,v in bundle.items() if k!='bundle_sha256'})
    page.goto(build_golden_page(tmp_path/'golden.html', bundle=bundle).as_uri())
    from playwright.sync_api import expect
    expect(page.locator('#question')).to_have_text(item['payload']['data']['question'])
    assert page.evaluate('window.compromised') is None
    assert page.evaluate("() => {try {goldenParse('{\"x\":1,\"x\":2}');return false;} catch(e){return true;}}")


def test_tampered_embedded_bundle_is_rejected(tmp_path,page):
    built=build_golden_page(tmp_path/'golden.html', bundle=issued())
    text=built.read_text()
    text=text.replace(issued()['bundle_sha256'], '0'*64)
    built.write_text(text)
    page.goto(built.as_uri())
    from playwright.sync_api import expect
    expect(page.locator('#error')).to_have_text('Bundle hash mismatch')
    assert page.locator('#export-truth').is_disabled()
