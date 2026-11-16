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
            html=build_golden_page(tmp_path / "golden.html", bundle=bundle)
            with sync_playwright() as p:
                cached=sorted((Path.home() / 'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
                browser=p.chromium.launch(executable_path=str(cached[-1]) if cached else None,headless=True)
                ctx=browser.new_context(accept_downloads=True,offline=True)
                page=ctx.new_page();requests=[]
                page.on('request',lambda r: requests.append(r.url) if r.url.startswith(('http:','https:')) else None)
                page.goto(html.as_uri())
                assert page.locator('#bundle-file').count() == 0
                page.get_by_role('button', name='Download my labels (JSON)').wait_for()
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
                resume=tmp_path/'resume.html';download.value.save_as(resume)
                page.reload()
                page.locator('#export-truth:not([disabled])').wait_for()
                assert page.locator('#progress').inner_text().startswith('1 / 1')
                page.locator('#note').fill('</script><script>window.injected=true</script>')
                page.reload()
                page.locator('#export-truth:not([disabled])').wait_for()
                assert page.locator('#note').input_value().startswith('</script>')
                with page.expect_download() as backup:
                    page.locator('#save-resume').click()
                backup.value.save_as(resume)
                # A portable backup must work in a fresh browser without storage.
                isolated=browser.new_context(accept_downloads=True,offline=True)
                isolated.add_init_script("Object.defineProperty(window,'localStorage',{get(){throw Error('blocked')}})")
                reopened=isolated.new_page();reopened.goto(resume.as_uri())
                reopened.locator('#export-truth:not([disabled])').wait_for()
                assert reopened.locator('#progress').inner_text().startswith('1 / 1')
                assert reopened.evaluate('window.injected') is None
                reopened.locator('#note').fill('Backup still works without browser storage')
                assert 'unavailable' in reopened.locator('#autosave-status').inner_text()
                with reopened.expect_download() as final_download:
                    reopened.locator('#export-truth').click()
                assert final_download.value.suggested_filename == 'golden-return.json'
                isolated.close()
                assert requests==[]
                screenshot=Path.home()/'.cache/agents/b-eval/offline-roundtrip.png'
                screenshot.parent.mkdir(parents=True,exist_ok=True);page.screenshot(path=str(screenshot),full_page=True)
                browser.close()
            value=load_json(returned)
            assert import_truth(db,value,actor_id=actor,workspace_id=workspace)['truths_inserted']==1
            value['truths'][0]['truth']['targets'][0]['value']='NaN'
            with pytest.raises(ValueError): import_truth(db,value,actor_id=actor,workspace_id=workspace)
            db.rollback()

def test_runtime_failures(tmp_path,monkeypatch):
    """D3 binds the merged runtime: missing configuration is retained, never a fake answer."""
    import asyncio
    from psycopg.conninfo import make_conninfo
    from infra.containers.test_support import migrated_test_database
    from railway_engine.evaluation.checkpoint.intake import import_truth
    from railway_engine.evaluation.checkpoint.runtime_adapter import EngineStore,run_turn,seal_database
    from railway_engine.evaluation.checkpoint.runner import run_suite,replay
    monkeypatch.delenv('RAIL_API_DATABASE_URL',raising=False)
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        with psycopg.connect(url) as db:
            bundle,doc,actor,workspace=db_helpers().issue(db)
            import_truth(db,doc,actor_id=actor,workspace_id=workspace)
            truth=db.execute('SELECT payload FROM eval.case_pool WHERE case_id=%s',(doc['truths'][0]['truth']['case_id'],)).fetchone()[0]
            seal_database(db)
        suite=dict(experiment_id='synthetic-runtime-smoke',cases=[truth],corpus=bundle['corpus'],start_state=bundle['start_state'],arms=[dict(id='engine',config={'live':False},model='unavailable')],repeats=2)
        with psycopg.connect(make_conninfo(url,user='rail_agent_writer'),autocommit=True) as api, psycopg.connect(make_conninfo(url,user='rail_eval_runner'),autocommit=True) as ev, psycopg.connect(make_conninfo(url,user='rail_record_reader'),autocommit=True) as evidence:
            store=EngineStore(tmp_path,api_db=api,eval_db=ev,evidence_db=evidence,actor_id=actor,workspace_id=workspace)
            result=asyncio.run(run_suite(suite,runtime=run_turn,store=store,deadline_s=1))
            assert len(result['outcomes'])==2
            assert all(r['outcome']=='failed' and r['reason']=='CONFIGURATION_MISSING' for r in result['outcomes'])
            before=ev.execute('SELECT count(*) FROM eval.case_exposure').fetchone()[0]
            report=replay(store.directory)
            assert report['metrics']['schema_valid']['eligible']==2
            assert report['metrics']['schema_valid']['failed']==2
            assert ev.execute('SELECT count(*) FROM eval.case_exposure').fetchone()[0]==before

def test_runtime_rejects_mutable_canonical_database(tmp_path):
    import pytest
    from infra.containers.test_support import migrated_test_database
    from railway_engine.evaluation.checkpoint.runtime_adapter import EngineStore
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        with psycopg.connect(url) as db:
            store=EngineStore(tmp_path,api_db=db,eval_db=db,evidence_db=db,actor_id='unused',workspace_id='unused')
            with pytest.raises(ValueError,match='publication'):
                store.prepare(dict(corpus={'entries':[]}),[])
