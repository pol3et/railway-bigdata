"""Real browser + retained statistics acceptance; only owns b-reports containers."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
from uuid import UUID, uuid4
from playwright.async_api import async_playwright

QUESTION='Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014; show both series and their change.'

def digest(snapshot):
    return {p['part']['data']['widgetId']:hashlib.sha256(json.dumps(p['part']['data'],sort_keys=True).encode()).hexdigest() for p in snapshot['parts'] if p['part']['type']=='data-widget'}

def database_evidence(report_id):
    report_id=str(UUID(report_id))
    query=f"""SELECT jsonb_build_object(
      'widgets',(SELECT coalesce(jsonb_agg(jsonb_build_object('widget_id',v.widget_id,'version',v.version,'spec_hash',v.spec_hash,'data_hash',v.data_hash,'metadata_hash',v.metadata_hash) ORDER BY v.widget_id,v.version),'[]') FROM serve.widget_version v JOIN serve.widget w ON w.id=v.widget_id JOIN conv.conversation c ON c.id=w.origin_conversation_id WHERE c.report_id='{report_id}'),
      'feedback',(SELECT coalesce(jsonb_agg(to_jsonb(f) ORDER BY f.created_at,f.id),'[]') FROM conv.feedback f JOIN conv.conversation c ON c.id=f.conversation_id WHERE c.report_id='{report_id}'),
      'report_versions',(SELECT count(*) FROM serve.report_version WHERE report_id='{report_id}'),
      'receipts',(SELECT count(*) FROM serve.report_action WHERE report_id='{report_id}'),
      'model_calls',(SELECT count(*) FROM ops.model_call))"""
    return json.loads(subprocess.check_output(['docker','exec','b-reports-database-1','psql','-U','rail_migrator','-d','railway','-At','-c',query],text=True))

async def main():
    parser=argparse.ArgumentParser();parser.add_argument('--base-url',required=True);parser.add_argument('--compose-project',required=True);parser.add_argument('--cases',default='save,reload,feedback,conflict,offline,restart');parser.add_argument('--output-dir',type=Path,required=True);a=parser.parse_args()
    assert a.compose_project=='b-reports'
    assert (Path.home()/'railway-data/README.md').is_file()
    a.output_dir.mkdir(parents=True,exist_ok=True)
    results=[];requests=[];console=[];before=None;after=None;db_before=None;db_after=None;success=False
    def write(name,value): (a.output_dir/name).write_text(json.dumps(value,indent=2)+'\n')
    async with async_playwright() as pw:
        executables=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        browser=await pw.chromium.launch(headless=True,executable_path=str(executables[-1]))
        context=await browser.new_context(viewport={'width':1600,'height':1000})
        page=await context.new_page()
        page.on('pageerror',lambda e:console.append(str(e)))
        page.on('request',lambda r:requests.append(dict(path=r.url.split(a.base_url)[-1],method=r.method,body=r.post_data_json)) if r.method in ('PUT','POST') and '/api/' in r.url else None)
        try:
            await page.goto(a.base_url)
            await page.get_by_label('Ask a railway question').fill(QUESTION)
            await page.get_by_role('button',name='Start report').click()
            await page.wait_for_url('**/r/**')
            await page.locator('.run-status').filter(has_text='completed').wait_for(timeout=60000)
            rid=page.url.rsplit('/',1)[-1];report_url=page.url
            async def snap():
                r=await page.request.get(a.base_url+'/api/reports/'+rid);assert r.ok,await r.text();return await r.json()
            async def saved(minimum):
                for _ in range(80):
                    value=await snap()
                    if value['report_version']>=minimum:return value
                    await asyncio.sleep(.2)
                raise AssertionError('Layout did not save')
            async def resize(delta=75):
                handle=page.locator('.react-resizable-handle-se').first
                box=await handle.bounding_box();assert box
                await page.mouse.move(box['x']+box['width']/2,box['y']+box['height']/2)
                await page.mouse.down();await page.mouse.move(box['x']+box['width']/2+delta,box['y']+box['height']/2+75,steps=8);await page.mouse.up()
            before=await snap();assert before['report_version']==0 and before['feedback']==[]
            assert digest(before)
            db_before=await asyncio.to_thread(database_evidence,rid)
            await page.screenshot(path=str(a.output_dir/'before.png'),full_page=True)
            await resize();first=await saved(1)
            assert first['layout'] and digest(first)==digest(before)
            results.append(dict(case='save',ok=True,version=first['report_version']))
            await page.reload();await page.locator('.tile').first.wait_for();reopened=await snap();assert reopened['layout']==first['layout']
            results.append(dict(case='reload',ok=True))
            await page.get_by_role('button',name='Dislike',exact=True).click()
            await page.get_by_text('Saving feedback…',exact=True).wait_for(state='hidden')
            feedback=(await snap())['feedback'][0];assert feedback['polarity']=='dislike'
            assert feedback['widget_versions_shown']==[dict(widget_id=i['item_id'],version=i['widget_version']) for i in first['layout']]
            await page.get_by_text('Explain (optional)',exact=True).click();await page.get_by_label('wrong number',exact=True).check()
            await page.get_by_label('Feedback explanation').fill('<b>Check this number</b> 😀')
            await page.get_by_role('button',name='Save explanation').click();await page.get_by_text('Saving feedback…',exact=True).wait_for(state='hidden')
            assert (await snap())['feedback'][0]['reason_tags']==['wrong_number']
            await page.reload();await page.get_by_role('button',name='Dislike',exact=True).wait_for()
            assert await page.get_by_role('button',name='Dislike',exact=True).get_attribute('aria-pressed')=='true'
            await page.get_by_role('button',name='Like',exact=True).click();await page.get_by_text('Saving feedback…',exact=True).wait_for(state='hidden')
            await page.get_by_role('button',name='Like',exact=True).click();await page.get_by_text('Saving feedback…',exact=True).wait_for(state='hidden')
            assert (await snap())['feedback'][0]['polarity']=='cleared';results.append(dict(case='feedback',ok=True))
            # Both pages read the same base, then a second tab wins before the first saves.
            second=await context.new_page();await second.goto(report_url);await second.locator('.tile').first.wait_for()
            state=await snap();body=dict(client_request_id=str(uuid4()),base_version=state['report_version'],layout=state['layout'])
            winner=await second.request.put(a.base_url+'/api/reports/'+rid+'/layout',data=body,headers={'origin':a.base_url});assert winner.ok
            await resize(-75);await page.get_by_role('button',name='Reload layout',exact=True).wait_for(timeout=15000)
            assert await page.evaluate('(key)=>!!localStorage.getItem(key)||!!localStorage.getItem(key+":inflight")','rail-layout:'+rid)
            await page.get_by_role('button',name='Reload layout',exact=True).click()
            await page.get_by_role('button',name='Apply retained draft',exact=True).click();await saved(state['report_version']+2);await second.close()
            results.append(dict(case='conflict',ok=True))
            # Real acknowledgement loss: upstream commits, browser receives a network error.
            lost=[]
            async def drop(route):
                if not lost:
                    response=await route.fetch();assert response.ok;lost.append(route.request.post_data_json);await route.abort()
                else:await route.continue_()
            await page.route('**/api/reports/*/layout',drop)
            state=await snap();await resize(75);await saved(state['report_version']+1)
            await page.get_by_text('Saved',exact=True).wait_for(timeout=15000)
            await page.unroute('**/api/reports/*/layout',drop)
            attempts=[r['body'] for r in requests if r['path'].endswith('/layout') and r['body']['client_request_id']==lost[0]['client_request_id']]
            assert len(attempts)>=2 and all(x==lost[0] for x in attempts)
            assert (await snap())['report_version']==state['report_version']+1
            results.append(dict(case='lost-ack',ok=True,attempts=len(attempts)))
            state=await snap();await context.set_offline(True);await resize(-75);await page.get_by_text('Save failed · retrying',exact=True).wait_for(timeout=15000)
            assert await page.evaluate('(key)=>!!localStorage.getItem(key+":inflight")','rail-layout:'+rid)
            await context.set_offline(False);await saved(state['report_version']+1)
            await page.get_by_text('Saved',exact=True).wait_for(timeout=15000)
            results.append(dict(case='offline',ok=True))
            before_restart=await snap()
            await page.goto('about:blank')
            await asyncio.to_thread(subprocess.run,['docker','restart','b-reports-api-1','b-reports-web-1'],check=True,capture_output=True)
            for _ in range(120):
                statuses=await asyncio.to_thread(subprocess.check_output,['docker','inspect','--format','{{.State.Health.Status}}','b-reports-api-1','b-reports-web-1'],text=True)
                if statuses.strip().splitlines()==['healthy','healthy']:break
                await asyncio.sleep(.5)
            await page.goto(report_url);await page.locator('.tile').first.wait_for();after=await snap()
            assert after['layout']==before_restart['layout'] and after['report_version']==before_restart['report_version']
            assert after['feedback']==before_restart['feedback'] and digest(after)==digest(before)
            assert sum(r['path']=='/api/chat' for r in requests)==1
            await page.screenshot(path=str(a.output_dir/'reopened.png'),full_page=True)
            results.append(dict(case='restart',ok=True,unchanged_widget_hashes=digest(after)))
            db_after=await asyncio.to_thread(database_evidence,rid)
            assert db_after['widgets']==db_before['widgets']
            assert db_after['model_calls']==db_before['model_calls']
            assert len(db_after['feedback'])==4 and db_after['feedback'][-1]['polarity']=='cleared'
            assert db_after['report_versions']==after['report_version']==5
            assert db_after['receipts']==9
            assert not console,console
            success=True
            print(json.dumps(dict(report_id=rid,cases=results,model_calls_during_workspace_operations=0)))
        finally:
            write('system.json',dict(cases=results,requested=a.cases,complete=success))
            write('report-before.json',before);write('report-after.json',after);write('feedback.json',db_after['feedback'] if db_after else [])
            write('database-before.json',db_before);write('database-after.json',db_after)
            write('console.json',console);(a.output_dir/'requests.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in requests))
            await browser.close()

if __name__=='__main__':asyncio.run(main())
