"""Real browser, retained statistics and saved-result restart on the owned stack."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request

from playwright.async_api import async_playwright

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from infra.containers.environment import project_containers

QUESTION="Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014; show both series, the visual gap, and each country's change."


def containers():
    rows=project_containers('b-bootstrap')
    for row in rows:
        labels=row['labels']
        assert labels.get('io.railway.lane')=='b-bootstrap' and labels.get('io.railway.lifecycle')=='lane'
    return {row['labels']['com.docker.compose.service']:row for row in rows}


def ledger():
    database=containers()['database']['id']
    query="SELECT json_build_object('model_calls',count(*),'profiles',array_agg(DISTINCT model_profile),'models',array_agg(DISTINCT model_id),'all_usage_known',bool_and(usage_known)) FROM ops.model_call"
    output=subprocess.run(['docker','exec',database,'psql','-U','rail_migrator','-d','railway','-At','-c',query],capture_output=True,text=True,check=True).stdout
    return json.loads(output)


async def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    base='http://localhost:3475'
    marker=Path.home()/'t9/README.md'
    if not marker.is_file(): raise ValueError('T9 marker missing')
    screens=Path.home()/'t9/<user>/data/RAILWAY/b-bootstrap/screenshots';screens.mkdir(parents=True,exist_ok=True)
    checks={}
    async with async_playwright() as pw:
        executables=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        if not executables: raise RuntimeError('Installed browser unavailable')
        browser=await pw.chromium.launch(headless=True,executable_path=str(executables[-1]))
        try:
            page=await browser.new_page(viewport={'width':1440,'height':1000})
            configuration=await (await page.request.get(base+'/api/configuration')).json()
            scripted=os.environ.get('RAIL_MODEL_PROFILE')=='scripted'
            assert bool(configuration['model_notice']) if scripted else bool(configuration['model'])
            await page.goto(base)
            await page.get_by_label('Ask a railway question').fill(QUESTION)
            await page.get_by_role('button',name='Start report').click()
            await page.wait_for_url('**/r/**',timeout=15000)
            await page.locator('.run-status').filter(has_text='completed').last.wait_for(timeout=60000)
            report=page.url.rsplit('/',1)[-1];saved=page.url
            snapshot=await (await page.request.get(base+'/api/reports/'+report)).json()
            (args.out/'turn.json').write_text(json.dumps(snapshot,indent=2)+'\n')
            await page.locator('.value-chip').filter(has_text='1718').wait_for()
            await page.locator('.value-chip').filter(has_text='57').wait_for()
            assert await page.locator('.tile').count()==1
            await page.locator('.vw-chart-view svg').first.wait_for(timeout=15000)
            checks['real_retained_comparison']=True
            await page.screenshot(path=str(screens/'comparison.png'),full_page=True)
            await page.locator('.value-chip').filter(has_text='1718').click()
            dialog=page.get_by_role('dialog',name='Evidence inspector')
            await dialog.wait_for();assert 'Both endpoint observations' in await dialog.inner_text()
            await page.screenshot(path=str(screens/'evidence.png'),full_page=True)
            checks['cited_evidence_inspection']=True
            before=ledger();(args.out/'ledger.json').write_text(json.dumps(before,indent=2)+'\n')
            owned=containers()
            subprocess.run(['docker','restart',owned['api']['id'],owned['web']['id']],check=True,capture_output=True)
            for _ in range(60):
                await asyncio.sleep(1)
                try:
                    with urllib.request.urlopen(base+'/api/configuration',timeout=2) as r:
                        if r.status==200: break
                except OSError: pass
            await page.goto(saved)
            await page.locator('.run-status').filter(has_text='completed').last.wait_for(timeout=30000)
            await page.locator('.vw-chart-view svg').first.wait_for(timeout=15000)
            assert await page.locator('.tile').count()==1
            reopened=await (await page.request.get(base+'/api/reports/'+report)).json()
            assert reopened['parts']==snapshot['parts']
            after=ledger();assert before==after
            checks['reopen_after_restart_without_new_calls']=True
            await page.screenshot(path=str(screens/'reopened.png'),full_page=True)
            (args.out/'restart.json').write_text(json.dumps({'report':report,'before':before,'after':after,'parts_unchanged':True},indent=2)+'\n')
            # Explicitly missing endpoint is a refusal, never fabricated data.
            await page.goto(base)
            await page.get_by_label('Ask a railway question').fill('Show the change in annual Eurostat rail passenger-kilometres in Hungary from 2010 to 2023, without substituting a national series.')
            await page.get_by_role('button',name='Start report').click()
            await page.wait_for_url('**/r/**',timeout=15000)
            await page.locator('.run-status').filter(has_text='refused').last.wait_for(timeout=60000)
            assert await page.locator('.tile').count()==0
            checks['missing_endpoint_refusal']=True
            checks.update(scripted_provider=scripted,live_provider_proved=not scripted)
            (args.out/'checks.json').write_text(json.dumps(checks,indent=2)+'\n')
            print(json.dumps(checks))
        finally: await browser.close()


if __name__=='__main__': asyncio.run(main())
