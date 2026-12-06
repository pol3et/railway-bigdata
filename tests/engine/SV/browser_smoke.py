"""Scripted browser → cited input → retained rows → restart/reopen acceptance."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from playwright.async_api import async_playwright
from railway_engine.acquisition.stats.parser import decode_window
from railway_engine.storage import Storage

QUESTION='Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014; show both series, the visual gap, and each country\'s change.'
ATTEMPT=Path(os.environ.get('RAIL_PACKET_DIR',Path(__file__).resolve().parents[3]/'.ship/orchestration/railway-design'))/'lanes/b-source-viewer/a3-fix'


def ledger(project):
    query="SELECT json_build_object('calls',count(*),'models',array_agg(DISTINCT model_id),'usage_known',bool_and(usage_known)) FROM ops.model_call"
    out=subprocess.check_output(['docker','exec',project+'-database-1','psql','-U','rail_migrator','-d','railway','-Atc',query],text=True)
    return json.loads(out)


async def main():
    parser=argparse.ArgumentParser();parser.add_argument('--base-url',default='http://localhost:3473');parser.add_argument('--project',default='b-source-viewer')
    parser.add_argument('--cases',default='normal,reload,restart,race');parser.add_argument('--output-dir',type=Path,default=Path.home()/'.cache/agents/pytest/b-source-viewer')
    parser.add_argument('--evidence-dir',type=Path,default=ATTEMPT);parser.add_argument('--live',action='store_true')
    a=parser.parse_args()
    if a.project!='b-source-viewer':raise ValueError('Only the assigned project is allowed')
    if a.live:raise ValueError('Plan ruling 3 authorizes model-free acceptance only')
    cases=a.cases.split(',');assert set(cases)<={'normal','reload','restart','race'}
    a.output_dir.mkdir(parents=True,exist_ok=True);a.evidence_dir.mkdir(parents=True,exist_ok=True)
    windows=[];snapshots=[];checks=[];errors=[];images=[];baseline=None;final=None
    async with async_playwright() as pw:
        executables=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        if not executables:raise RuntimeError('Installed browser unavailable')
        browser=await pw.chromium.launch(headless=True,executable_path=str(executables[-1]))
        page=await browser.new_page(viewport={'width':1440,'height':1000})
        page.on('pageerror',lambda e:errors.append(str(e)))
        async def screenshot(name):
            path=a.output_dir/(name+'.png');await page.screenshot(path=str(path),full_page=True)
            images.append(dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        async def snapshot():
            r=await page.request.get(a.base_url+'/api/reports/'+page.url.rsplit('/',1)[-1]);assert r.ok
            data=await r.json();snapshots.append(data);return data
        async def inspect_inputs():
            await page.locator('.value-chip').filter(has_text='1718').click()
            inspector=page.get_by_role('dialog',name='Evidence inspector');await inspector.wait_for()
            assert 'Recorded calculation' in await inspector.inner_text()
            buttons=inspector.get_by_role('button',name='Open stored copy',exact=True)
            assert await buttons.count()==2
            values=[]
            for i in range(2):
                async with page.expect_response(lambda r:'/window?' in r.url) as wait:
                    await buttons.first.click()
                response=await wait.value;assert response.ok,await response.text()
                data=await response.json();assert data['window'] is not None,data
                t=data['target'];meta=await page.request.get(a.base_url+f"/api/evidence/{t['evidence_id']}?run_id={t['run_id']}")
                captures=(await meta.json())['captures'];cap=next(c for c in captures if c['fetch_id']==t['fetch_id'] and c['reading_id']==t['reading_id'])
                path=Path.home()/'railway-data/raw'/Storage.key(t['artifact_sha'])
                assert hashlib.sha256(path.read_bytes()).hexdigest()==t['artifact_sha']
                with path.open('rb') as source:expected=decode_window(source,cap['selector'],dict(rows_before=2,rows_after=2,columns=[]))
                assert data['window']==expected|{'source_hash':t['artifact_sha']}
                await inspector.locator('table').nth(i).wait_for()
                focused=inspector.locator('[aria-label="Cited cell"]').nth(i)
                assert await focused.inner_text()==expected['rows'][expected['focus']['r']][expected['focus']['c']]
                assert await focused.evaluate('el => { const r=document.createRange();r.selectNodeContents(el);return r.getClientRects().length===1; }'), 'Numeric source lexeme wraps across lines'
                values.append(data);windows.append(data)
            assert await inspector.get_by_role('link',name='Publisher source').count()==2
            await screenshot('windows-'+str(len(windows)))
            await page.get_by_role('button',name='Close evidence inspector').click()
            return values
        try:
            config=await (await page.request.get(a.base_url+'/api/configuration')).json()
            assert config['model']=='scripted-test' and config['model_notice']
            await page.goto(a.base_url);await page.get_by_label('Ask a railway question').fill(QUESTION)
            await page.get_by_role('button',name='Start report').click();await page.wait_for_url('**/r/**')
            await page.locator('.run-status').filter(has_text='completed').last.wait_for(timeout=60000)
            await page.locator('.value-chip').filter(has_text='1718').wait_for();await snapshot()
            baseline=await asyncio.to_thread(ledger,a.project)
            assert baseline['models']==['scripted-test']
            original=await inspect_inputs();checks.append({'case':'normal','ok':True})
            if 'reload' in cases:
                await page.reload();await page.locator('.value-chip').filter(has_text='1718').wait_for()
                assert await inspect_inputs()==original;await snapshot();checks.append({'case':'reload','ok':True})
            if 'restart' in cases:
                report=page.url;await page.goto('about:blank')
                await asyncio.to_thread(subprocess.run,['docker','restart',a.project+'-api-1'],capture_output=True,check=True)
                for _ in range(120):
                    status=await asyncio.to_thread(subprocess.check_output,['docker','inspect','--format','{{.State.Health.Status}}',a.project+'-api-1'],text=True)
                    if status.strip()=='healthy':break
                    await asyncio.sleep(.25)
                else:raise RuntimeError('API did not become healthy')
                await page.goto(report);await page.locator('.value-chip').filter(has_text='1718').wait_for()
                assert await inspect_inputs()==original;await snapshot();checks.append({'case':'restart','ok':True})
            if 'race' in cases:
                held=asyncio.Event();release=asyncio.Event();first_evidence=original[0]['target']['evidence_id']
                async def delay(route):
                    response=await route.fetch()
                    if first_evidence in route.request.url:held.set();await release.wait()
                    try:await route.fulfill(response=response)
                    except Exception:pass  # The obsolete transport is intentionally aborted.
                await page.route('**/api/evidence/**',delay)
                await page.locator('.value-chip').filter(has_text='1718').click();await asyncio.wait_for(held.wait(),10)
                await page.locator('.value-chip').filter(has_text='57').click()
                panel=page.get_by_role('dialog',name='Evidence inspector');await panel.wait_for()
                before=await panel.inner_text();assert 'HU' in before
                release.set();await page.wait_for_timeout(400);assert await panel.inner_text()==before
                await page.unroute('**/api/evidence/**',delay);checks.append({'case':'race','ok':True})
                await screenshot('race')
            await page.set_viewport_size({'width':390,'height':900});await screenshot('mobile')
            assert await page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
            final=await asyncio.to_thread(ledger,a.project);assert baseline==final
            assert not errors,errors
        finally:
            if len(checks)<len(cases):
                await screenshot('failure');(a.output_dir/'failure.txt').write_text(await page.locator('body').inner_text())
            (a.evidence_dir/'system.json').write_text(json.dumps(dict(scripted=True,real_model_calls=False,cases=checks,console_errors=errors,images=images),indent=2)+'\n')
            (a.evidence_dir/'source-windows.json').write_text(json.dumps(windows,indent=2)+'\n')
            (a.evidence_dir/'events.jsonl').write_text(''.join(json.dumps(s)+'\n' for s in snapshots))
            (a.evidence_dir/'ledger.json').write_text(json.dumps(dict(before_open=baseline,after_reopen=final),indent=2)+'\n')
            (a.evidence_dir/'checks.txt').write_text('\n'.join(f"{c['case']}: PASS" for c in checks)+'\n')
            await browser.close()
    print(json.dumps(dict(cases=checks,source_windows=len(windows),additional_model_calls=final['calls']-baseline['calls'],console_errors=len(errors))))

if __name__=='__main__':asyncio.run(main())
