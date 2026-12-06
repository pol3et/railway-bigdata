"""Real browser/API/SQL integration against independently decoded retained cells."""
import asyncio
import csv
import io
import json
import os
from pathlib import Path
from uuid import uuid4
import httpx
import psycopg
from playwright.async_api import async_playwright
from railway_engine.bootstrap.retained import default_manifest
from railway_engine.storage import Storage

OUT=Path(os.environ.get('RAIL_PACKET_DIR',Path(__file__).resolve().parents[3]/'.ship/orchestration/railway-design'))/'lanes/b-lookup/a2-impl'
BASE='http://localhost:3482'


def save(name,value):
    (OUT/(name+'.json')).write_text(json.dumps(value,indent=2,default=str)+'\n')


def native(geo,period):
    key=('rail_pa_quartal' if '-Q' in period else 'rail_pa_total')+':data'
    item=next(i for i in default_manifest()['captures'] if i['item_key']==key)
    path=Path.home()/'railway-data/raw'/Storage.key(item['sha256'])
    rows=list(csv.DictReader(io.StringIO(path.read_text(encoding='utf-8-sig'))))
    matches=[r for r in rows if r['geo']==geo and r['TIME_PERIOD']==period and r['unit']=='MIO_PKM']
    assert len(matches)==1,(geo,period,len(matches))
    return matches[0]


def parts(snapshot,kind):return [p['part']['data'] for p in snapshot['parts'] if p['part']['type']==kind]


async def scenario(case,env,local,compose):
    checks={};snapshots=[];requests=[]
    async with httpx.AsyncClient(base_url=BASE,headers={'origin':BASE},timeout=90,trust_env=False) as client:
        async def ask(question):
            boot=(await client.post('/api/conversations',json=dict(client_request_id=str(uuid4()),title='Native lookup probe'))).json()
            request=dict(conversation_id=boot['conversation_id'],report_id=boot['report_id'],client_request_id=str(uuid4()),
                message=dict(id=str(uuid4()),text=question),selection=[],answer_to=None)
            response=await client.post('/api/chat',json=request);assert response.status_code==200,response.text
            snap=(await client.get('/api/reports/'+request['report_id'])).json()
            snapshots.append(snap);requests.append(request)
            save('events',snapshots)
            return request,response,snap
        if case in ('normal','system'):
            for geo,period in [('AT','2014'),('HU','2023-Q2')]:
                expected=native(geo,period)
                request,response,snap=await ask(f'{geo} rail passenger kilometres {period}')
                assert parts(snap,'data-run')[-1]['status']=='completed',parts(snap,'data-run')
                answer=parts(snap,'data-answer')[-1]
                assert answer['answerType']=='key_number' and len(answer['claims'])==1,answer
                assert expected['OBS_VALUE'] in answer['claims'][0]['text'],(answer,expected)
                display=(await client.get('/api/runs/'+response.headers['x-run-id']+'/display')).json()
                save('display-'+geo,display)
                assert 'calculation' not in json.dumps(display)
                assert len(parts(snap,'data-widget'))==1
                assert (await client.post('/api/chat',json=request)).text==response.text
                checks[geo+'-'+period]=dict(value=expected['OBS_VALUE'],unit='MIO_PKM',replay=True)
        if case=='edges':
            for suffix,reason in [(' [scope-attack]','REQUEST_SCOPE_MISMATCH'),(' [stale-binding]','REQUEST_SCOPE_MISMATCH'),(' [provider-error]','MODEL_UNAVAILABLE'),(' [unknown-usage]','USAGE_UNKNOWN'),(' [malformed-output]','INVALID_MODEL_OUTPUT')]:
                _,_,snap=await ask('AT rail passenger kilometres 2014'+suffix)
                assert parts(snap,'data-run')[-1]['finishReason']==reason,parts(snap,'data-run')
                assert not parts(snap,'data-widget')
                checks[reason]=True
            boot=(await client.post('/api/conversations',json=dict(client_request_id=str(uuid4()),title='Cancellation probe'))).json()
            cancel_request=dict(conversation_id=boot['conversation_id'],report_id=boot['report_id'],client_request_id=str(uuid4()),
                message=dict(id=str(uuid4()),text='AT rail passenger kilometres 2014'),selection=[],answer_to=None)
            async with client.stream('POST','/api/chat',json=cancel_request) as response:
                run_id=response.headers['x-run-id']
                cancelled=await client.post('/api/runs/'+run_id+'/cancel',json={})
                assert cancelled.status_code==200
                await response.aread()
            snap=(await client.get('/api/reports/'+boot['report_id'])).json()
            assert parts(snap,'data-run')[-1]['status']=='cancelled',parts(snap,'data-run')
            assert not parts(snap,'data-widget')
            checks['cancellation_no_late_commit']=True
            for geo,period in [('HU','2023'),('AT','1900')]:
                _,_,snap=await ask(f'{geo} rail passenger kilometres {period}')
                terminal=parts(snap,'data-run')[-1];assert terminal['status']=='refused',terminal
                assert terminal['finishReason'].startswith('LOOKUP_'),terminal
                assert parts(snap,'data-answer')[-1]['claims']==[]
                assert len(parts(snap,'data-widget'))==1
                checks[geo+'-'+period]=terminal['finishReason']
        if case=='system':
            async with async_playwright() as pw:
                exe=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
                assert exe,'Installed browser required'
                browser=await pw.chromium.launch(executable_path=str(exe[-1]),headless=True)
                page=await browser.new_page(viewport={'width':1440,'height':1000})
                images=Path.home()/'railway-data/b-lookup/screenshots';images.mkdir(parents=True,exist_ok=True)
                errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                captured=[]
                page.on('request',lambda r:captured.append(r.post_data_json) if r.method=='POST' and r.url.endswith('/api/chat') else None)
                try:
                    await page.goto(BASE)
                    await page.get_by_label('Ask a railway question').fill("Austria's rail passenger-km in 2014")
                    await page.get_by_role('button',name='Start report').click()
                    await page.wait_for_url('**/r/**')
                    await page.locator('.run-status').filter(has_text='completed').last.wait_for(timeout=60000)
                    expected=native('AT','2014')['OBS_VALUE']
                    await page.locator('.value-chip').filter(has_text=expected).wait_for()
                    assert await page.locator('.tile').count()==1
                    await page.screenshot(path=str(images/'lookup.png'))
                    async def open_source():
                        await page.locator('.value-chip').filter(has_text=expected).click()
                        inspector=page.get_by_role('dialog',name='Evidence inspector');await inspector.wait_for()
                        assert 'Recorded calculation' not in await inspector.inner_text()
                        async with page.expect_response(lambda r:'/window?' in r.url) as pending:
                            await inspector.get_by_role('button',name='Open stored copy',exact=True).click()
                        response=await pending.value;assert response.ok,await response.text()
                        window=await response.json();assert window['window'] is not None,window
                        focus=window['window']['focus'];rows=window['window']['rows']
                        assert rows[focus['r']][focus['c']]==expected,(rows,focus,expected)
                        assert len(rows)>1
                        await page.screenshot(path=str(images/'source.png'))
                        await page.get_by_role('button',name='Close evidence inspector').click()
                        return window
                    before=await open_source();save('source-locators',[before])
                    report=page.url
                    snap=await (await page.request.get(BASE+'/api/reports/'+report.rsplit('/',1)[-1])).json()
                    snapshots.append(snap);save('events',snapshots)
                    await page.goto('about:blank')
                    await asyncio.to_thread(compose,['restart','api','web'])
                    for _ in range(120):
                        try:
                            if (await client.get('/health')).status_code==200:break
                        except httpx.HTTPError:pass
                        await asyncio.sleep(.5)
                    await page.goto(report)
                    await page.locator('.value-chip').filter(has_text=expected).wait_for(timeout=30000)
                    after=await open_source();assert after==before
                    assert await page.locator('.tile').count()==1
                    assert captured
                    replay=await client.post('/api/chat',json=captured[0]);assert replay.status_code==200
                    reopened=(await client.get('/api/reports/'+report.rsplit('/',1)[-1])).json()
                    assert reopened==snap
                    save('reopen',reopened)
                    await page.goto(BASE)
                    await page.get_by_label('Ask a railway question').fill('HU rail passenger kilometres 2023')
                    await page.get_by_role('button',name='Start report').click();await page.wait_for_url('**/r/**')
                    await page.locator('.run-status').filter(has_text='refused').last.wait_for(timeout=60000)
                    assert await page.locator('.tile').count()==1
                    assert await page.locator('.value-chip').count()==0
                    assert not errors,errors
                    checks.update(browser=True,source_window=True,restart=True,reopen=True,replay_single_widget=True,suppressed=True)
                finally:
                    await page.screenshot(path=str(images/'final.png'))
                    (OUT/'browser-state.txt').write_text(await page.locator('body').inner_text())
                    await browser.close()
        with psycopg.connect(local['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
            scopes=db.execute("SELECT args FROM conv.tool_call WHERE tool_name='request_scope' ORDER BY started_at").fetchall()
            save('request-scope',[r[0] for r in scopes])
            assert db.execute("SELECT count(*) FROM conv.tool_call WHERE tool_name='analyze'").fetchone()[0]==0
            for label in ('API','AGENT','EVIDENCE','WORKSPACE'):
                with psycopg.connect(local['RAIL_'+label+'_DATABASE_URL'],autocommit=True) as conn:
                    assert conn.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0] is False
            checks['actual_runtime_roles']=True
            save('stored-results',[r[0] for r in db.execute("""SELECT jsonb_build_object(
                'handle',handle,'kind',kind,'row_count',row_count,'columns',columns,'output',output,
                'evidence_manifest_sha',evidence_manifest_sha,'source_asof',source_asof,'system_asof',system_asof,
                'render_tables',jsonb_build_object('query_ref',render_tables->'query_ref','binding',render_tables->'binding',
                    'row_lineage',render_tables->'row_lineage','manifest_handle',render_tables->'manifest_handle'))
                FROM serve.derived_result WHERE render_tables->'query_ref'->>'tool'='stats_query'""").fetchall()])
    return checks
