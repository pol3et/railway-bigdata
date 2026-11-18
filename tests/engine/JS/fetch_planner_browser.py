"""Actual browser -> planner -> source offer -> real PDF -> stored Ask retry.

Statistics, interpretation and the record-to-link association are explicitly
fixtures. No answer card, fetch response or parser publication is intercepted.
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


async def run(out):
    scope=json.loads((out/'system-scope.json').read_text());base='http://localhost:3502'
    images=Path.home()/'t9/<user>/data/RAILWAY/b-fetch/a3-finish/screenshots'/out.name;images.mkdir(parents=True,exist_ok=True)
    def write(name,value):(out/name).write_text(json.dumps(value,indent=2,default=str)+'\n')
    async def stack(action):
        value=await asyncio.to_thread(subprocess.run,[sys.executable,'-m','tests.engine.JS.fetch_system',action,
            '--planner-proof','--evidence',str(out),'--images',str(out/'images.json')],cwd=ROOT,
            text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        (out/('system-'+action+'.txt')).write_text(value.stdout)
        assert value.returncode==0,action+' failed'
    def ledger():
        with psycopg.connect('postgresql://rail_migrator@127.0.0.1:55502/railway') as db:
            return db.execute('SELECT count(*) FROM ops.model_call WHERE workspace_id=%s',(scope['workspace_id'],)).fetchone()[0]
    await stack('pause-fetch');await stack('pause-parser')
    requests=[];errors=[];shots=[]
    async with async_playwright() as pw:
        executable=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))[-1]
        browser=await pw.chromium.launch(headless=True,executable_path=str(executable))
        page=await browser.new_page(viewport={'width':1440,'height':1100})
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('request',lambda req:requests.append(dict(path=req.url.removeprefix(base),body=req.post_data_json))
            if req.method=='POST' and req.url in (base+'/api/chat',base+'/api/fetch') else None)
        async def snapshot():
            result=await page.request.get(base+'/api/reports/'+scope['report_id']);assert result.ok,await result.text()
            return await result.json()
        async def shot(name,focus=None):
            if focus is not None:await focus.scroll_into_view_if_needed()
            path=images/(name+'.png');await page.screenshot(path=str(path),full_page=True);shots.append(dict(name=name,path=str(path)))
        try:
            await page.goto(base+'/r/'+scope['report_id'])
            await page.get_by_role('textbox',name='Ask a follow-up').fill(scope['question'])
            await page.get_by_role('button',name='Send question').click()
            await page.get_by_role('button',name='Fetch linked source',exact=True).wait_for(timeout=65000)
            parent=await snapshot();write('planner-parent-before.json',parent)
            part=next(p for p in parent['parts'] if p['part']['type']=='data-answer' and p['part']['data']['nextActions'])
            run_id=part['run_id'];action=next(a for a in part['part']['data']['nextActions'] if a['kind']=='fetch_source')
            offer_id=action['ref']
            before=ledger();assert before==2,'Initial planning should have two settled scripted calls'
            async def status():
                result=await page.request.get(base+'/api/fetch/offers/'+offer_id+'?conversation_id='+scope['conversation_id'])
                assert result.ok,await result.text()
                return (await result.json())['status']
            control=page.locator('[data-offer-id="'+offer_id+'"]')
            button=control.get_by_role('button',name='Fetch linked source',exact=True)
            await page.wait_for_function('(id)=>!document.querySelector(`[data-offer-id="${id}"] button`)?.disabled',arg=offer_id)
            await button.evaluate('(button)=>{button.click();button.click()}')
            await control.locator('[data-state="queued"]').wait_for(timeout=15000)
            queued=await status();await shot('planner-fetch-queued',control)
            await page.reload();await control.locator('[data-state="queued"]').wait_for()
            assert (await status())['request_id']==queued['request_id']
            await stack('resume-fetch')
            await control.locator('[data-state="stored"]').wait_for(timeout=180000)
            stored=await status();assert stored['artifact_sha'] and not stored['terminal'];await shot('planner-fetch-stored',control)
            await stack('restart-api');await page.reload()
            await control.locator('[data-state="stored"]').wait_for(timeout=30000)
            assert (await status())['request_id']==queued['request_id']
            await stack('resume-parser')
            await control.locator('[data-state="parsed"]').wait_for(timeout=480000)
            parsed=await status();assert parsed['reading_id'] and parsed['document_id'];await shot('planner-fetch-parsed',control)
            assert ledger()==before
            assert len([r for r in requests if r['path']=='/api/fetch'])==1
            assert (await snapshot())['parts']==parent['parts']
            await control.get_by_role('button',name='Ask again',exact=True).click()
            await page.wait_for_function('()=>!Array.from(document.querySelectorAll(".composer small")).some(n=>n.textContent?.includes("Working"))',timeout=65000)
            # The report read waits for the real terminal, not a network response stub.
            for _ in range(60):
                child=await snapshot()
                answers=[p for p in child['parts'] if p['part']['type']=='data-answer' and p['run_id']!=run_id]
                if answers and not child['active_run_ids']:break
                await asyncio.sleep(1)
            else:raise AssertionError('Stored retry did not produce a terminal child answer')
            child_run=answers[-1]['run_id']
            assert [p for p in child['parts'] if p['run_id']==run_id]==[p for p in parent['parts'] if p['run_id']==run_id]
            chats=[r['body'] for r in requests if r['path']=='/api/chat']
            assert len(chats)==2 and chats[-1]['message'] is None and chats[-1]['action']==parsed['ask_again']['action']
            replay=await page.request.post(base+'/api/chat',data=chats[-1],headers={'origin':base})
            assert replay.ok and replay.headers['x-run-id']==child_run
            events=await page.request.get(base+'/api/runs/'+child_run+'/events')
            assert events.ok and await events.text()==await replay.text()
            assert (await snapshot())['parts']==child['parts']
            assert ledger()==before
            with psycopg.connect('postgresql://rail_migrator@127.0.0.1:55502/railway',row_factory=dict_row) as db:
                offer=db.execute('SELECT * FROM acq.fetch_offer WHERE offer_id=%s',(offer_id,)).fetchone()
                assert str(offer['link_id'])==scope['link_id'] and str(offer['origin_run_id'])==run_id
                versions=db.execute('SELECT ask_id,parent_ask_id,parent_version,origin_run_id,pipeline_sha256,snapshot_sha256 FROM conv.ask_version WHERE origin_run_id=ANY(%s::uuid[])',([run_id,child_run],)).fetchall()
                assert len(versions)==2
                parent_ask=next(v for v in versions if str(v['origin_run_id'])==run_id)
                child_ask=next(v for v in versions if str(v['origin_run_id'])==child_run)
                assert child_ask['parent_ask_id']==parent_ask['ask_id'] and child_ask['parent_version']==1
                clocks=db.execute('SELECT run_id,context FROM conv.run_control WHERE run_id=ANY(%s::uuid[])',([run_id,child_run],)).fetchall()
                old=next(v['context'] for v in clocks if str(v['run_id'])==run_id)
                fresh=next(v['context'] for v in clocks if str(v['run_id'])==child_run)
                assert fresh['source_asof']>old['source_asof'] and fresh['task_id']!=old['task_id']
                manifests=db.execute('SELECT agent_run_id,sha FROM serve.evidence_manifest WHERE agent_run_id=ANY(%s::uuid[])',([run_id,child_run],)).fetchall()
                assert len(manifests)==2 and len({m['sha'] for m in manifests})==2
                receipt=db.execute('SELECT root_run_id FROM acq.fetch_request WHERE request_id=%s',(queued['request_id'],)).fetchone()
                jobs=db.execute('SELECT processor_key,status FROM ops.run WHERE root_run_id=%s',(receipt['root_run_id'],)).fetchall()
                assert {r['processor_key'] for r in jobs}=={'acq.fetch@2','doc.page_images@1','doc.parse_on_request@2'}
                assert all(r['status']=='succeeded' for r in jobs)
                settlements=db.execute('''SELECT s.amount_micro_usd,m.model_id,m.usage_known FROM ops.spend_entry s
                    JOIN ops.model_call m ON m.id=s.model_call_id AND m.workspace_id=s.workspace_id
                    WHERE s.workspace_id=%s AND s.kind='settlement' ''',(scope['workspace_id'],)).fetchall()
                assert len(settlements)==2 and all(r['model_id']=='scripted-test' and r['usage_known'] for r in settlements)
                spend=sum(r['amount_micro_usd'] for r in settlements);assert spend==0
            opens=[json.loads(line) for line in (out/'gateway-constructions.jsonl').read_text().splitlines()]
            assert len(opens)==1 and all(not r['action'] for r in opens)
            assert not errors,errors
            await shot('planner-fetch-retried',page.locator('.fetch-control').last);write('planner-parent-after.json',child)
            write('planner-system.json',dict(status='PASS',fixture_statistics=True,synthetic_link_lineage=True,
                production_emitter=True,production_retry=True,browser=True,fetch_posts=1,
                states=[queued,stored,parsed],parent_run=run_id,child_run=child_run,versions=versions,
                initial_scripted_calls=before,fetch_retry_model_delta=ledger()-before,gateway_constructions=opens,
                parent_unchanged=True,retry_replay_identical=True,fresh_clocks=clocks,manifests=manifests,jobs=jobs,
                settlements=settlements,live_calls=0,spend_micro_usd=spend))
            print('PASS: real planner emitted held source; browser double-click/reload/restart recovered; public PDF parsed; typed Ask again created fresh compiled child; parent unchanged; fetch/retry model delta=0; no retry gateway. Fixture statistics/link lineage; no live calls.')
        except BaseException:
            await shot('planner-failure')
            write('planner-failure-snapshot.json',await snapshot())
            raise
        finally:
            write('planner-screenshots.json',shots);write('planner-browser-errors.json',errors);await browser.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--evidence',type=Path,required=True)
    asyncio.run(run(parser.parse_args().evidence.resolve()))
