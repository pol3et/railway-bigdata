"""Browser evidence for saved controls, scoped edits, five views and recovery."""
import argparse,asyncio,json,subprocess
from pathlib import Path
from playwright.async_api import async_playwright

async def main():
    p=argparse.ArgumentParser();p.add_argument('--base-url',default='http://localhost:3463');p.add_argument('--project',default='b-edit');p.add_argument('--cases',default='edit,views,undo,reload,restart');p.add_argument('--output-dir',type=Path,default=Path.home()/'.cache/agents/b-edit/system');a=p.parse_args()
    if a.project!='b-edit':raise ValueError('Only b-edit is owned by this driver')
    a.output_dir.mkdir(parents=True,exist_ok=True)
    seed=json.loads(subprocess.check_output(['docker','exec',a.project+'-api-1','python','-m','tests.engine.BE.seed'],text=True))
    wid=seed['widgets']['line']['widget_id'];console=[];results=[];reports=[seed['report_id']]
    def prepared(name):
        return json.loads(subprocess.check_output(['docker','exec',a.project+'-api-1','python','-c',
            'import json; from tests.engine.BE.seed import publish,'+name+'; print(json.dumps(publish('+name+'())))'],text=True))
    async with async_playwright() as pw:
        executables=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        if not executables:raise RuntimeError('Existing Chromium unavailable')
        browser=await pw.chromium.launch(headless=True,executable_path=str(executables[-1]));page=await browser.new_page(viewport=dict(width=1500,height=1200))
        page.on('pageerror',lambda e:console.append(str(e)))
        try:
            await page.goto(a.base_url+'/r/'+seed['report_id']);await page.locator('.tile').nth(4).wait_for(timeout=15000)
            tile=page.locator('[data-widget-id="'+wid+'"]')
            await tile.get_by_label('View',exact=True).wait_for();await page.wait_for_timeout(500)
            if 'views' in a.cases:
                assert await page.locator('.tile').count()==5
                assert await page.locator('.vw-key-value').evaluate("el=>{const a=el.getBoundingClientRect(),b=el.closest('.tile-body').getBoundingClientRect();return a.top>=b.top&&a.bottom<=b.bottom;}"), 'Key number is clipped by tile controls'
                for preset in seed['widgets']:assert await page.locator('[data-widget-id="'+seed['widgets'][preset]['widget_id']+'"] .tile-subtitle').get_attribute('data-preset')==preset
                await page.screenshot(path=str(a.output_dir/'five-views.png'),full_page=True);results.append('five existing renderers visible')
            await tile.get_by_label('View',exact=True).select_option('table')
            assert await tile.locator('.version').inner_text()=='Version 1'
            await tile.get_by_role('button',name='Discard',exact=True).click()
            assert await tile.get_by_label('View',exact=True).input_value()=='line'
            await tile.get_by_label('View',exact=True).select_option('table');await tile.get_by_role('button',name='Apply',exact=True).click()
            await page.wait_for_function("id=>document.querySelector('[data-widget-id=\"'+id+'\"] .version')?.textContent==='Version 2'",arg=wid)
            await page.screenshot(path=str(a.output_dir/'edit.png'),full_page=True);results.append('Apply v2, Discard zero writes')
            if 'undo' in a.cases:
                await tile.get_by_role('button',name='Undo last change',exact=True).click()
                await page.wait_for_function("id=>document.querySelector('[data-widget-id=\"'+id+'\"] .version')?.textContent==='Version 3'",arg=wid)
                assert await tile.locator('.tile-subtitle').get_attribute('data-preset')=='line';results.append('call undo restores line as v3')
            if 'reload' in a.cases:
                await page.reload();await page.wait_for_function("id=>document.querySelector('[data-widget-id=\"'+id+'\"] .version')?.textContent==='Version 3'",arg=wid);results.append('reload keeps v3')
            if 'restart' in a.cases:
                subprocess.run(['docker','restart',a.project+'-api-1',a.project+'-web-1'],check=True,capture_output=True)
                await page.wait_for_timeout(3000);await page.reload();await page.wait_for_function("id=>document.querySelector('[data-widget-id=\"'+id+'\"] .version')?.textContent==='Version 3'",arg=wid)
                results.append('API/web restart keeps v3')
            await page.screenshot(path=str(a.output_dir/'reopened.png'),full_page=True)
            snapshot=await (await page.request.get(a.base_url+'/api/reports/'+seed['report_id'])).json()
            (a.output_dir/'versions.json').write_text(json.dumps(snapshot,indent=2))
            if 'undo' in a.cases:
                turn=prepared('prepare_turn');reports.append(turn['report_id']);target=turn['widgets']['line']['widget_id']
                await page.goto(a.base_url+'/r/'+turn['report_id'])
                edited=page.locator('[data-widget-id="'+target+'"]')
                await edited.get_by_role('button',name='Undo answer',exact=True).click()
                await page.wait_for_function("id=>document.querySelector('[data-widget-id=\"'+id+'\"] .version')?.textContent==='Version 5'",arg=target)
                results.append('synthetic three-edit turn undo restores v1 content as v5')
                dependent=prepared('prepare_scenarios');reports.append(dependent['report_id']);target=dependent['widgets']['line']['widget_id']
                await page.goto(a.base_url+'/r/'+dependent['report_id'])
                edited=page.locator('[data-widget-id="'+target+'"]')
                await edited.get_by_text('cannot be undone while later edits depend on it',exact=False).wait_for()
                assert await edited.get_by_label('Base period',exact=True).input_value()=='2011'
                assert await edited.get_by_role('button',name='Undo answer',exact=True).is_disabled()
                assert await edited.get_by_role('button',name='Undo last change',exact=True).is_enabled()
                await page.screenshot(path=str(a.output_dir/'dependency.png'),full_page=True)
                results.append('dependent undo names intervening v3 and offers explicit call undo')
            if 'edit' in a.cases:
                await page.goto(a.base_url)
                await page.get_by_label('Ask a railway question').fill('Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014; show both series and changes.')
                await page.get_by_role('button',name='Start report').click();await page.wait_for_url('**/r/**',timeout=15000)
                await page.locator('.run-status').filter(has_text='completed').last.wait_for(timeout=45000)
                real_id=page.url.rsplit('/',1)[-1]
                reports.append(real_id)
                await page.locator('.tile-title').first.click()
                await page.get_by_label('Ask a follow-up').fill('Index to 2010, mark estimates, and add the EU average.')
                await page.get_by_role('button',name='Send question').click()
                await page.get_by_role('button',name='Published EU total',exact=False).wait_for(timeout=30000)
                assert await page.locator('.tile .version').first.inner_text()=='Version 2'
                await page.screenshot(path=str(a.output_dir/'real-index-question.png'),full_page=True)
                await page.get_by_role('button',name='Published EU total',exact=False).click()
                await page.locator('.run-status').filter(has_text='partial').last.wait_for(timeout=30000)
                real=await (await page.request.get(a.base_url+'/api/reports/'+real_id)).json()
                terminal=[p['part']['data'] for p in real['parts'] if p['part']['type']=='data-run'][-1]
                assert terminal['finishReason']=='BASE_MISSING',terminal
                assert await page.locator('.tile .version').first.inner_text()=='Version 2'
                await page.screenshot(path=str(a.output_dir/'base-missing.png'),full_page=True)
                base=page.get_by_label('Base period',exact=True)
                await base.select_option('2011');await page.get_by_role('button',name='Apply',exact=True).click()
                await page.wait_for_function("()=>document.querySelector('.tile .version')?.textContent==='Version 3'")
                await page.reload();await page.wait_for_function("()=>document.querySelector('.tile .version')?.textContent==='Version 3'")
                results.append('real HU/AT index; EU question resumes same task; missing EU base preserves v2; explicit 2011 base v3 survives reload')
                (a.output_dir/'real-versions.json').write_text(json.dumps(real,indent=2))
                (a.output_dir/'events.jsonl').write_text('\n'.join(json.dumps(p) for p in real['parts'])+'\n')
            exported=json.loads(subprocess.check_output(['docker','exec',a.project+'-api-1','python','-c',
                'import json; from tests.engine.BE.seed import evidence; print(json.dumps(evidence('+repr(reports)+')))'],text=True))
            for key,filename in [('versions','versions.json'),('lineage','lineage.json'),('model_calls','model-calls.json')]:
                (a.output_dir/filename).write_text(json.dumps(exported[key],indent=2))
            if 'undo' in a.cases:
                restored=[v for v in exported['versions'] if v['widget_id']==turn['widgets']['line']['widget_id']]
                assert len(restored)==5
                assert len(restored[-1]['reverts'])==3
                for key in ('spec_hash','data_hash','metadata_hash'):
                    assert restored[-1][key]==restored[0][key],key
            assert all(c['amount_micro_usd']==0 for c in exported['model_calls']['ledger'])
            assert not console,console
        finally:
            (a.output_dir/'console.json').write_text(json.dumps(console,indent=2))
            (a.output_dir/'system.json').write_text(json.dumps(dict(provider='scripted existing statistics provider; zero paid model calls',passed=results,unverified=[] if any(r.startswith('real HU/AT') for r in results) else ['Real HU/AT edit/resume system case did not complete.']),indent=2))
            await browser.close()
    print(json.dumps(dict(passed=results,full_plan_system_test='passed' if any(r.startswith('real HU/AT') for r in results) else 'incomplete')))
    return 0
if __name__=='__main__':raise SystemExit(asyncio.run(main()))
