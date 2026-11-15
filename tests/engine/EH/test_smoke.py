"""D2 offline browser → one return → real SQL intake; D3 runtime follows below."""
import importlib.util
import json
import os
from pathlib import Path
import psycopg
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[3]

def db_helpers():
    spec=importlib.util.spec_from_file_location("eh_db_tests",ROOT / "db/tests/EH/test_truth.py")
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

def test_offline_roundtrip(tmp_path):
    from infra.containers.test_support import migrated_test_database
    from labelling.build_pages import build_golden_page
    from railway_engine.evaluation.checkpoint.intake import import_truth
    from railway_engine.evaluation.checkpoint.contracts import load_json
    import pytest
    with migrated_test_database(None,"postgresql://postgres@127.0.0.1:55430/postgres") as url:
        with psycopg.connect(url) as db:
            bundle,_,actor,workspace=db_helpers().issue(db)
            path=tmp_path / "bundle.json";path.write_text(json.dumps(bundle))
            html=build_golden_page(tmp_path / "golden.html")
            with sync_playwright() as p:
                cached=sorted((Path.home() / 'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
                browser=p.chromium.launch(executable_path=str(cached[-1]) if cached else None,headless=True)
                ctx=browser.new_context(accept_downloads=True,offline=True)
                page=ctx.new_page();requests=[]
                page.on('request',lambda r: requests.append(r.url) if r.url.startswith(('http:','https:')) else None)
                page.goto(html.as_uri());page.locator('#bundle-file').set_input_files(path)
                page.locator('#answerable').select_option('true')
                page.locator('#add-target').click()
                page.locator('[data-field=id]').fill('value')
                entry=bundle['evidence'][0]
                page.locator('[data-field=subject_id]').fill(entry['record_id'])
                page.locator('[data-field=measure_id]').fill('synthetic')
                page.locator('[data-field=period]').fill('2023')
                page.locator('[data-field=value]').fill('12.50')
                page.locator('[data-field=unit]').select_option('MIO_PKM')
                page.locator('[data-field=tolerance]').fill('0')
                page.locator('#evidence-obligation').fill('value')
                page.locator('[data-evidence]').first.check()
                page.locator('#human-confirm').check()
                page.locator('#save-truth').click()
                assert page.locator('#error').inner_text()=='', page.locator('#error').inner_text()
                with page.expect_download() as download:
                    page.locator('#export-truth').click()
                    assert page.locator('#error').inner_text()=='', page.locator('#error').inner_text()
                returned=tmp_path / 'return.json';download.value.save_as(returned)
                with page.expect_download() as download:
                    page.locator('#save-resume').click()
                resume=tmp_path/'resume.json';download.value.save_as(resume)
                page.reload();page.locator('#bundle-file').set_input_files(resume)
                assert page.locator('#progress').inner_text().startswith('1 / 1')
                assert requests==[]
                screenshot=Path.home()/'.cache/agents/b-eval/offline-roundtrip.png'
                screenshot.parent.mkdir(parents=True,exist_ok=True);page.screenshot(path=str(screenshot),full_page=True)
                browser.close()
            value=load_json(returned)
            assert import_truth(db,value,actor_id=actor,workspace_id=workspace)['truths_inserted']==1
            value['truths'][0]['truth']['targets'][0]['value']='NaN'
            with pytest.raises(ValueError): import_truth(db,value,actor_id=actor,workspace_id=workspace)
            db.rollback()
