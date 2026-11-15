"""U8/U9/U23: typed independent truth, offline export/resume and inert source text."""
import json
from pathlib import Path
import pytest
from labelling.build_pages import build_golden_page

def test_empty_shell_loads_no_network(tmp_path, page):
    built=build_golden_page(tmp_path / "golden.html")
    page.goto(built.as_uri())
    assert page.locator('#bundle-file').count()==1
    assert page.locator('#golden-title').inner_text()=="Independent golden cases"
    assert page.locator('#export-truth').is_disabled()

def test_browser_hash_parity(tmp_path,page):
    from railway_engine.review import digest
    page.goto(build_golden_page(tmp_path / "golden.html").as_uri())
    value={"ű":"Österreich","small":0.00000001,"zero":-0.0,"array":[True,None]}
    assert page.evaluate("async v => goldenDigest(v)",value)==digest(value)

def test_evidence_obligations_can_be_set_per_source(tmp_path,page):
    root=Path(__file__).resolve().parents[2]
    page.goto(build_golden_page(tmp_path/'golden.html').as_uri())
    page.locator('#bundle-file').set_input_files(root/'tests/fixtures/EH/bundle.json')
    from playwright.sync_api import expect
    expect(page.locator('[data-obligations]').first).to_be_visible()
    page.locator('[data-obligations]').first.fill('value, definition')
    with page.expect_download() as downloaded:page.locator('#save-resume').click()
    path=tmp_path/'resume.json';downloaded.value.save_as(path)
    page.reload();page.locator('#bundle-file').set_input_files(path)
    expect(page.locator('[data-obligations]').first).to_have_value('value, definition')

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
    path=tmp_path/'bundle.json';path.write_text(json.dumps(bundle))
    page.goto(build_golden_page(tmp_path/'golden.html').as_uri())
    page.locator('#bundle-file').set_input_files(path)
    from playwright.sync_api import expect
    expect(page.locator('#question')).to_have_text(item['payload']['data']['question'])
    assert page.evaluate('window.compromised') is None
    assert page.evaluate("() => {try {goldenParse('{\"x\":1,\"x\":2}');return false;} catch(e){return true;}}")
