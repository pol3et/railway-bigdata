"""Browser acceptance on real retained statistics; output stays in tool scratch."""
import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import os
import sys
from urllib.parse import urlsplit
from playwright.async_api import async_playwright

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
QUESTION="Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014; show both series, the visual gap, and each country's change."
REFUSAL="Show the change in annual Eurostat rail passenger-kilometres in Hungary from 2010 to 2023, without substituting a national series."
PARTIAL="Show the change in annual Eurostat rail passenger-kilometres in Hungary from 2010 to 2023."

async def main():
    p=argparse.ArgumentParser();p.add_argument('--live',action='store_true');p.add_argument('--base-url',default='http://localhost:3457');p.add_argument('--cases',default='happy,refusal');p.add_argument('--compose-project',default='b-xweb');p.add_argument('--output-dir',type=Path,default=Path.home()/'.cache/agents/pytest/eng-xweb');a=p.parse_args()
    ports={'b-xweb':('55457','3457'),'rail-b-truth-tf':('55467','3467')}
    if a.compose_project not in ports:raise ValueError('Only assigned browser-test projects are owned by this harness')
    postgres_port,web_port=ports[a.compose_project]
    if urlsplit(a.base_url).port!=int(web_port):raise ValueError('Browser URL must use the assigned project port')
    a.output_dir.mkdir(parents=True,exist_ok=True)
    cases=a.cases.split(',');results=[];console=[];snapshots=[];lineage=[];streams=[];pending=set()
    if a.live and 'error-retry' in cases:raise ValueError('Injected provider failure is a scripted-only case')
    async with async_playwright() as pw:
        executables=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        if not executables:raise RuntimeError('Installed Chromium headless shell unavailable')
        browser=await pw.chromium.launch(headless=True,executable_path=str(executables[-1]))
        page=await browser.new_page(viewport={'width':1440,'height':1000})
        page.on('console',lambda msg:console.append({'type':msg.type,'text':msg.text}) if msg.type=='error' else None)
        page.on('pageerror',lambda exc:console.append({'type':'pageerror','text':str(exc)}))
        config_response=await page.request.get(a.base_url+'/api/configuration')
        config=await config_response.json()
        assert (config['model']=='gpt-6-luna' and not config['model_notice']) if a.live else bool(config['model_notice']),config
        async def capture_response(response):
            if '/events?after_seq=' not in response.url:return
            try:streams.append(dict(path=response.url.split(a.base_url)[-1],sse=await response.text()))
            except Exception:pass  # Disconnect intentionally aborts the subscription, not the producer.
        def observe(response):
            task=asyncio.create_task(capture_response(response));pending.add(task);task.add_done_callback(pending.discard)
        page.on('response',observe)
        async def start(question):
            await page.goto(a.base_url)
            await page.get_by_label('Ask a railway question').fill(question)
            if a.live:await page.screenshot(path=str(a.output_dir/'question-typed.png'))
            await page.get_by_role('button',name='Start report').click()
            await page.wait_for_url('**/r/**',timeout=15000)
            if a.live:await page.screenshot(path=str(a.output_dir/'progress.png'))
        async def snapshot():
            report=page.url.rsplit('/',1)[-1]
            response=await page.request.get(a.base_url+'/api/reports/'+report)
            assert response.ok,await response.text()
            data=await response.json();snapshots.append(data);return data
        async def completed(status='completed'):
            await page.locator('.run-status').filter(has_text=status).last.wait_for(timeout=60000)
            data=await snapshot();term=[p for p in data['parts'] if p['part']['type']=='data-run'][-1]
            assert term['part']['data']['status']==status,term
            return data
        async def save(name,width):
            await page.set_viewport_size({'width':width,'height':1000});await page.wait_for_timeout(800)
            assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Horizontal overflow'
            await page.screenshot(path=str(a.output_dir/f'{name}-{width}.png'),full_page=True)
        try:
            if 'happy' in cases:
                await start(QUESTION);data=await completed()
                await page.locator('.value-chip').filter(has_text='1718').wait_for()
                await page.locator('.value-chip').filter(has_text='57').wait_for()
                assert await page.locator('.tile').count()==1
                await page.locator('.vw-chart-view svg').first.wait_for(timeout=15000)
                for width in (1440,390): await save('happy',width)
                await page.set_viewport_size({'width':1440,'height':1000})
                await page.locator('.value-chip').filter(has_text='1718').click()
                await page.get_by_role('dialog',name='Evidence inspector').wait_for()
                assert 'Both endpoint observations' in await page.get_by_role('dialog').inner_text()
                for width in (1440,390): await save('inspector',width)
                await page.get_by_role('button',name='Close evidence inspector').click()
                await page.locator('.vw-chart [data-row-id]').first.click()
                await page.get_by_role('dialog',name='Evidence inspector').wait_for()
                await page.get_by_text('Capture identity',exact=True).first.click()
                assert 'reading id' in await page.get_by_role('dialog').inner_text()
                await page.get_by_role('button',name='Close evidence inspector').click()
                for part in data['parts']:
                    if part['part']['type']=='data-source':
                        response=await page.request.get(a.base_url+f"/api/evidence/{part['part']['data']['evidenceId']}?run_id={part['run_id']}")
                        assert response.ok;lineage.append(await response.json())
                await page.reload();await completed();assert await page.locator('.tile').count()==1
                if a.live:await save('after-reload',1440)
                results.append({'case':'happy','ok':True,'claims':['AT 1718 MIO_PKM','HU 57 MIO_PKM'],'source_captures':len(lineage)})
            if 'refusal' in cases:
                await start(REFUSAL);data=await completed('refused')
                assert not any(p['part']['type']=='data-widget' for p in data['parts'])
                assert data['parts'][-1]['part']['data']['finishReason']=='REQUEST_SCOPE_AMBIGUOUS'
                await save('refusal',1440)
                results.append({'case':'refusal','ok':True})
            if 'partial' in cases:
                await start(PARTIAL);data=await completed('partial')
                assert data['parts'][-1]['part']['data']['finishReason']=='PARTIAL_COVERAGE'
                answer=next(p['part']['data'] for p in reversed(data['parts']) if p['part']['type']=='data-answer')
                assert answer['claims']==[]
                assert any('ENDPOINT_MISSING' in c['detail'] for c in answer['coverage'])
                assert any(p['part']['type']=='data-widget' for p in data['parts'])
                assert await page.locator('.tile').count()==1
                await save('partial',1440)
                results.append({'case':'partial','ok':True,'numeric_claims':0,'calculation_refusal':'ENDPOINT_MISSING'})
            # A delay creates a deterministic reload/stop window without delaying SQL locks.
            for case in ('reload','cancel','restart','error-retry'):
                if case not in cases:continue
                env={**os.environ,'COMPOSE_PROJECT_NAME':a.compose_project,'RAIL_POSTGRES_PORT':postgres_port,'RAIL_WEB_PORT':web_port,
                     'RAIL_SCRIPTED_DELAY_MS':'500' if case!='error-retry' else '0','RAIL_SCRIPTED_FAULT':'once-after-widget' if case=='error-retry' else ''}
                await asyncio.to_thread(subprocess.run,[sys.executable,str(ROOT/'tests/engine/ST/test_reconfigure.py')],env=env,check=True)
                await start(QUESTION)
                if case=='reload':
                    await page.reload();await completed();assert await page.locator('.tile').count()==1
                elif case=='cancel':
                    await page.get_by_role('button',name='Stop',exact=True).click();await completed('cancelled')
                elif case=='restart':
                    report_url=page.url
                    await page.goto('about:blank')
                    await asyncio.to_thread(subprocess.run,['docker','restart',a.compose_project+'-api-1'],check=True,capture_output=True)
                    for _ in range(120):
                        status=await asyncio.to_thread(subprocess.check_output,['docker','inspect','--format','{{.State.Health.Status}}',a.compose_project+'-api-1'],text=True)
                        if status.strip()=='healthy':break
                        await asyncio.sleep(.25)
                    await page.goto(report_url);await completed('failed')
                    await save('after-restart',1440)
                else:
                    await completed('partial');assert await page.locator('.tile').count()==1
                    await page.get_by_role('button',name='Retry',exact=True).click();await completed()
                    assert await page.locator('.tile').count()==2
                results.append({'case':case,'ok':True})
        finally:
            if len(results)<len(cases):
                await page.screenshot(path=str(a.output_dir/'failure.png'),full_page=True)
                (a.output_dir/'failure.txt').write_text(await page.locator('body').inner_text())
            ledger=None
            if a.live:
                from tests.engine.ST.test_live_support import export_ledger
                ledger=await asyncio.to_thread(export_ledger,dict(os.environ),a.output_dir/'join-ledger.txt')
                assert ledger['calls'] and all(c['model_id']=='gpt-6-luna' and c['reasoning_effort']=='low' for c in ledger['calls'])
            (a.output_dir/'system.json').write_text(json.dumps({'question':QUESTION,'runtime':'engine','real_model_call':bool(ledger and any(c['usage_known'] for c in ledger['calls'])),'results':results},indent=2)+'\n')
            (a.output_dir/'console.json').write_text(json.dumps(console,indent=2)+'\n')
            (a.output_dir/'lineage.json').write_text(json.dumps(lineage,indent=2)+'\n')
            (a.output_dir/'events.jsonl').write_text(''.join(json.dumps(s)+'\n' for s in snapshots))
            await browser.close()
            await asyncio.gather(*list(pending),return_exceptions=True)
            (a.output_dir/'browser-events.jsonl').write_text(''.join(json.dumps(s)+'\n' for s in streams))
            if any(case in cases for case in ('reload','cancel','restart','error-retry')):
                reset={**os.environ,'COMPOSE_PROJECT_NAME':a.compose_project,'RAIL_POSTGRES_PORT':postgres_port,'RAIL_WEB_PORT':web_port,
                    'RAIL_SCRIPTED_DELAY_MS':'0','RAIL_SCRIPTED_FAULT':''}
                await asyncio.to_thread(subprocess.run,[sys.executable,str(ROOT/'tests/engine/ST/test_reconfigure.py')],env=reset,check=True)
        assert not console,console
        print(json.dumps({'ok':True,'cases':results,'console_errors':len(console)}))

if __name__=='__main__':asyncio.run(main())
