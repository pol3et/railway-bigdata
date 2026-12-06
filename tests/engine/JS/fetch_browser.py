"""Real fetch HTTP/worker/browser proof, with explicitly synthetic saved intent.

This driver does not claim the production planner offered a relevant source.
It uses no network interception and never fabricates publication results.
"""
import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys

import psycopg
from psycopg.rows import dict_row
from playwright.async_api import async_playwright

ROOT=Path(__file__).resolve().parents[3]


async def main():
    parser=argparse.ArgumentParser();parser.add_argument('--evidence',type=Path,required=True)
    args=parser.parse_args();out=args.evidence.resolve()
    scope=json.loads((out/'system-scope.json').read_text());base='http://localhost:3502'
    images=Path.home()/'railway-data/b-fetch/screenshots'
    assert (Path.home()/'railway-data/README.md').is_file();images.mkdir(parents=True,exist_ok=True)
    def write(name,value):(out/name).write_text(json.dumps(value,indent=2,default=str)+'\n')
    async def stack(action):
        result=await asyncio.to_thread(subprocess.run,[sys.executable,'-m','tests.engine.JS.fetch_system',action,
            '--evidence',str(out),'--images',str(out/'images.json')],cwd=ROOT,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        (out/('smoke-'+action+'.txt')).write_text(result.stdout)
        if result.returncode:raise RuntimeError(action+' failed; see its evidence log')
    def ledger():
        with psycopg.connect('postgresql://rail_migrator@127.0.0.1:55502/railway') as db:
            return db.execute('SELECT count(*) FROM ops.model_call WHERE workspace_id=%s',(scope['workspace_id'],)).fetchone()[0]
    before_calls=ledger();requests=[];errors=[];shots=[]
    await stack('pause-fetch');await stack('pause-parser')
    async with async_playwright() as pw:
        executables=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        if not executables:raise RuntimeError('Installed Chromium is required; no download attempted')
        browser=await pw.chromium.launch(headless=True,executable_path=str(executables[-1]))
        page=await browser.new_page(viewport={'width':1440,'height':1000})
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.on('request',lambda req:requests.append(req.post_data_json) if req.method=='POST' and req.url==base+'/api/fetch' else None)
        async def screenshot(name):
            path=images/(name+'.png');await page.screenshot(path=str(path),full_page=True)
            shots.append(dict(name=name,path=str(path)))
        async def snapshot():
            response=await page.request.get(base+'/api/reports/'+scope['report_id']);assert response.ok
            return await response.json()
        async def status():
            response=await page.request.get(base+'/api/fetch/offers/'+scope['offer']['offer_id']+'?conversation_id='+scope['conversation_id'])
            assert response.ok,await response.text()
            return (await response.json())['status']
        try:
            await page.goto(base+'/r/'+scope['report_id'])
            button=page.get_by_role('button',name='Fetch source',exact=True)
            await button.wait_for();await page.wait_for_function("!Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Fetch source')?.disabled")
            parent=await snapshot();write('system-parent-before.json',parent)
            await button.evaluate('(button)=>{button.click();button.click()}')
            await page.locator('.fetch-progress[data-state="queued"]').wait_for(timeout=20000)
            queued=await status();assert queued['state']=='queued';await screenshot('fetch-queued')
            await page.reload();await page.locator('.fetch-progress[data-state="queued"]').wait_for()
            assert (await status())['request_id']==queued['request_id']
            await stack('resume-fetch')
            await page.locator('.fetch-progress[data-state="stored"]').wait_for(timeout=180000)
            stored=await status();assert stored['artifact_sha'] and not stored['terminal'];await screenshot('fetch-stored')
            await stack('restart-api');await page.reload()
            await page.locator('.fetch-progress[data-state="stored"]').wait_for(timeout=30000)
            assert (await status())['request_id']==queued['request_id']
            await stack('resume-parser')
            await page.locator('.fetch-progress[data-state="parsed"]').wait_for(timeout=480000)
            parsed=await status();assert parsed['reading_id'] and parsed['document_id'] and parsed['terminal']
            chip=page.get_by_role('button',name='Ask again',exact=True);await chip.wait_for();assert await chip.is_enabled()
            assert parsed['ask_again']['action']==dict(kind='ask_patch',stored_ask_ref=scope['offer']['stored_ask_ref'],patch_ref=scope['offer']['patch_ref'])
            await screenshot('fetch-parsed');await page.reload()
            await page.locator('.fetch-progress[data-state="parsed"]').wait_for()
            assert (await status())['request_id']==queued['request_id'] and len(requests)==1
            assert (await snapshot())['parts']==parent['parts']
            with psycopg.connect('postgresql://rail_migrator@127.0.0.1:55502/railway',row_factory=dict_row) as db:
                receipt=db.execute('SELECT request_id,root_run_id FROM acq.fetch_request WHERE request_id=%s',(queued['request_id'],)).fetchone()
                runs=db.execute('SELECT id,processor_key,status,error_code FROM ops.run WHERE root_run_id=%s ORDER BY queued_at,id',(receipt['root_run_id'],)).fetchall()
                assert {r['processor_key'] for r in runs}<={'acq.fetch@2','doc.page_images@1','doc.parse_on_request@2'}
                assert all(r['status']=='succeeded' for r in runs),runs
            after_calls=ledger();assert after_calls==before_calls==0
            assert not errors,errors
            write('system-fetch.json',dict(synthetic_intent=True,production_emitter_proven=False,
                states=[queued,stored,parsed],post_requests=requests,runs=runs,ledger_before=before_calls,
                ledger_after=after_calls,old_answer_unchanged=True,api_restart_recovered=True,ask_again_dispatched=False))
            print('PASS: queued -> stored -> parsed; one POST; reload and API restart recover; parent unchanged; zero model rows. Synthetic offer only; production emitter and Ask again execution remain separate gates.')
        finally:
            write('screenshots.json',shots);write('browser-errors.json',errors);await browser.close()


if __name__=='__main__':asyncio.run(main())
