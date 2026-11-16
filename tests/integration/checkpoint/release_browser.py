"""One-shot live journey. Browser actions are never retried after submission.

Independent CSV/Decimal oracles use retained publisher bytes, not the application's
parser or calculator. SQL reads are allowlisted and run in read-only transactions.
"""
import asyncio
import csv
from decimal import Decimal, ROUND_HALF_UP, localcontext
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.parse import urlparse

from release_receipt import artifact, atomic_json, digest, inventory


def validate_request(request):
    if len(json.dumps(request).encode())>131072: raise ValueError('oversized request')
    if len(request['message']['text'])>20000: raise ValueError('oversized message')
    for selection in request['selection']:
        rows=selection.get('row_ids',[])
        if len(rows)>256 or len(rows)!=len(set(rows)): raise ValueError('invalid selection rows')


def assert_recovery(before, after, calls_before, calls_after):
    assert before==after, 'saved report/source/version identity changed'
    assert calls_before==calls_after, 'reopening made another model call'


def validate_events(events):
    if not events: raise ValueError('missing terminal event')
    sequences={}; terminals=set(); identities=set()
    for event in events:
        run=event.get('run_id','test');seq=event['seq'];part=event['part']
        if seq<=sequences.get(run,0): raise ValueError('duplicate/out-of-order event sequence')
        sequences[run]=seq
        identity=(run,event.get('part_id',part.get('id')),seq)
        if identity in identities: raise ValueError('duplicate event identity')
        identities.add(identity)
        if part['type']=='data-run' and part['data']['status'] in ('completed','partial','refused','failed','cancelled'):
            terminals.add(run)
    if terminals!=set(sequences): raise ValueError('missing terminal event')


def csv_oracle(path):
    rows={}
    with Path(path).open(encoding='utf-8-sig',newline='') as stream:
        for row in csv.DictReader(stream):
            if row['unit']!='MIO_PKM': continue
            key=(row['geo'],row['TIME_PERIOD'])
            if key in rows: raise ValueError('ambiguous publisher series')
            raw=row['OBS_VALUE'].strip()
            rows[key]=dict(value=str(Decimal(raw)) if raw else None,flag=row.get('OBS_FLAG',''),unit=row['unit'])
    return rows


def index_value(value, base):
    with localcontext() as context:
        context.prec=50
        return format((Decimal(value)*100/Decimal(base)).quantize(Decimal('0.000000000001'),rounding=ROUND_HALF_UP),'f')


def sql_json(project, query):
    if project!='b-release': raise ValueError('foreign project')
    # Fixed queries only; neither credentials nor environment values enter output.
    output=subprocess.check_output(['docker','exec',project+'-database-1','psql','-X','-q','-U','rail_migrator',
                                    '-d','railway','-At','-v','ON_ERROR_STOP=1','-c',
                                    'BEGIN READ ONLY; '+query+'; COMMIT;'],text=True,timeout=30)
    return json.loads(output)


def runtime_roles(project):
    return sql_json(project,"SELECT json_object_agg(rolname,rolsuper) FROM pg_roles WHERE rolname IN ('lane_api','lane_agent','lane_evidence','lane_workspace')")


def ledger_snapshot(project):
    return sql_json(project,"""SELECT json_build_object(
      'calls',coalesce((SELECT json_agg(json_build_object('id',id,'model_id',model_id,'model_profile',model_profile,
        'input_tokens',input_tokens,'output_tokens',output_tokens,'usage_known',usage_known,'status',status,
        'agent_run_id',agent_run_id,'response_artifact_sha',response_artifact_sha) ORDER BY created_at,id) FROM ops.model_call),'[]'),
      'entries',coalesce((SELECT json_agg(json_build_object('id',id,'kind',kind,'model_call_id',model_call_id,
        'amount_micro_usd',amount_micro_usd,'reverses_entry_id',reverses_entry_id) ORDER BY created_at,id) FROM ops.spend_entry),'[]'),
      'attempts',coalesce((SELECT json_agg(json_build_object('request_id',request_id,'action',action,
        'admitted',params->'admitted','budget_scope',params->'budget_scope') ORDER BY at,id)
        FROM ops.admin_action WHERE action='model_attempt_started'),'[]'),
      'reconciliation',coalesce((SELECT json_agg(json_build_object('attempt_id',attempt_id,'state',state,
        'outstanding_reservation',outstanding_reservation,'settlement',settlement)) FROM admin.v_model_reconciliation),'[]'),
      'settled_micro_usd',(SELECT coalesce(sum(amount_micro_usd),0) FROM ops.spend_entry WHERE kind IN ('settlement','adjustment')),
      'reserved_micro_usd',(SELECT coalesce(sum(amount_micro_usd),0) FROM ops.spend_entry WHERE kind IN ('reservation','release')),
      'unresolved_attempts',(SELECT count(*) FROM admin.v_model_reconciliation WHERE state!='settled'))""")


def saved_state(project):
    return sql_json(project,"""SELECT json_build_object(
      'versions',coalesce((SELECT json_agg(json_build_object('widget_id',widget_id,'version',version,
        'widget_version_id',widget_version_id,'spec_hash',spec_hash,'data_hash',data_hash,'metadata_hash',metadata_hash,
        'agent_run_id',agent_run_id,'result_id',result_id,'reverts',reverts) ORDER BY widget_id,version) FROM serve.widget_version),'[]'),
      'results',coalesce((SELECT json_agg(json_build_object('id',id,'handle',handle,'agent_run_id',agent_run_id,
        'kind',kind,'columns',columns,'output',output,'coverage',coverage,'evidence_manifest_sha',evidence_manifest_sha,
        'input_manifest_digest',input_manifest_digest,'output_digest',output_digest,
        'binding',render_tables->'binding') ORDER BY id) FROM serve.derived_result),'[]'))""")


def parts(snapshot, kind):
    return [p['part']['data'] for p in snapshot['parts'] if p['part']['type']==kind]


def verify_result_rows(results, oracle, *, indexed=False, partial=False):
    """Verify actual output rows, including country/period/unit and missing cells."""
    matches=[]
    for result in results:
        output=result.get('output')
        if not isinstance(output,list): continue
        selected=[r for r in output if 'values' in r and {'geo','period','value'}<=r['values'].keys()]
        if not selected: continue
        keys={(r['values']['geo'],r['values']['period']) for r in selected}
        expected={(g,str(y)) for g in ('HU','AT') for y in range(2010,2024 if partial else 2015)}
        if keys!=expected: continue
        if indexed and result['kind']!='widget_execution': continue
        if not indexed and result['kind']!='stats_query': continue
        columns={c['name']:c for c in result['columns']}
        assert columns['value']['unit_code']==('index' if indexed else 'MIO_PKM'),columns['value']
        assert result['evidence_manifest_sha'], 'unfrozen result'
        for row in selected:
            key=(row['values']['geo'],row['values']['period']);target=oracle[key];cell=row['cells']['value']
            if target['value'] is None:
                assert cell['value'] is None and cell['missing_reason'], (key,cell)
            else:
                wanted=index_value(target['value'],oracle[(key[0],'2010')]['value']) if indexed else target['value']
                assert Decimal(cell['value'])==Decimal(wanted),(key,cell,wanted)
                assert cell['missing_reason'] is None
                if 'p' in target['flag']: assert cell['value_status']=='provisional'
                if 'e' in target['flag']: assert cell['value_status']=='estimated_publisher'
        matches.append(result)
    assert matches, 'no saved output with the exact requested keys and definition'
    return matches


async def journey(base_url, project, out, media):
    from playwright.async_api import async_playwright, expect
    from railway_engine.bootstrap.retained import default_manifest
    from railway_engine.storage import Storage
    if project!='b-release' or base_url!='http://localhost:3488': raise ValueError('foreign browser target')
    out=Path(out);media=Path(media);out.mkdir(parents=True,exist_ok=True);media.mkdir(parents=True,exist_ok=True)
    specs={c['id']:c for c in inventory()['cases'] if c['transport']=='live'}
    records={key:dict(spec,status='not_run',terminal=False,artifacts=[],reason='not executed') for key,spec in specs.items()}
    for key in ('audit','project'): records[key].update(status='blocked',reason='upstream path not available per plan rulings')
    errors=[];requests=[];screens=[];reports={};windows=[]
    raw=Path(os.environ.get('RAIL_RAW_ROOT',Path.home()/'t9/<user>/data/RAILWAY/raw'))
    captures=default_manifest()['captures']
    for capture in captures:
        assert digest(raw/Storage.key(capture['sha256']))==capture['sha256'], 'retained capture changed'
    annual=next(c for c in captures if c['item_key']=='rail_pa_total:data')
    oracle=csv_oracle(raw/Storage.key(annual['sha256']))
    atomic_json(out/'capture-manifest.json',default_manifest())
    atomic_json(out/'oracle.json',{g+':'+p:v for (g,p),v in oracle.items() if g in ('HU','AT')})
    initial=ledger_snapshot(project);atomic_json(out/'ledger-before.json',initial)
    async with async_playwright() as pw:
        choices=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        browser=await pw.chromium.launch(headless=True,**({'executable_path':str(choices[-1])} if choices else {}))
        context=await browser.new_context(viewport={'width':1440,'height':1000});page=await context.new_page()
        page.on('pageerror',lambda error:errors.append(str(error)))
        def capture_request(request):
            if request.method=='POST' and request.url.endswith('/api/chat'):
                body=request.post_data_json;validate_request(body);requests.append(body)
        page.on('request',capture_request)
        async def snap():
            response=await page.request.get(base_url+'/api/reports/'+page.url.rsplit('/',1)[-1]);assert response.ok
            value=await response.json();validate_events(value['parts']);return value
        async def case(key, action):
            try:
                proof=await asyncio.wait_for(action(),timeout=150)
                assert not errors,errors
                path=out/(key+'.json');atomic_json(path,proof)
                shot=media/(key+'.png');await page.screenshot(path=str(shot),full_page=True)
                records[key].update(status='pass',terminal=True,artifacts=[artifact(path),artifact(shot)],reason='live assertions passed')
                screens.append(artifact(shot))
            except Exception as exc:
                path=out/(key+'-failure.json');atomic_json(path,{'type':type(exc).__name__,'reason':str(exc)})
                records[key].update(status='blocked' if isinstance(exc,(TimeoutError,asyncio.TimeoutError)) else 'fail',
                                    reason=type(exc).__name__+': '+str(exc),artifacts=[artifact(path)])
            finally:
                atomic_json(out/'live-cases.json',list(records.values()))
                atomic_json(out/'requests.json',requests)
        async def ask(key):
            before=ledger_snapshot(project)
            if before['unresolved_attempts'] or before['reserved_micro_usd'] or before['settled_micro_usd']>=200000:
                raise ValueError('no next paid action while usage unresolved or cap exhausted')
            await page.goto(base_url);await page.get_by_label('Ask a railway question').fill(specs[key]['prompt'])
            # Exactly one click. No retries around a model-bearing action.
            await page.get_by_role('button',name='Start report').click();await page.wait_for_url('**/r/**',timeout=30000)
            await expect(page.locator('.run-status').last).to_have_text(__import__('re').compile('completed|partial|refused|failed'),timeout=90000)
            snapshot=await snap();reports[key]={'url':page.url,'snapshot':snapshot}
            return snapshot
        async def comparison():
            snapshot=await ask('comparison')
            assert parts(snapshot,'data-run')[-1]['status']=='completed'
            await expect(page.locator('.tile')).to_have_count(1)
            await expect(page.locator('.tile canvas, .tile svg').first).to_be_visible()
            state=saved_state(project);verify_result_rows(state['results'],oracle)
            answer=parts(snapshot,'data-answer')[-1];assert answer['claims']
            for geo in ('AT','HU'):
                difference=Decimal(oracle[(geo,'2014')]['value'])-Decimal(oracle[(geo,'2010')]['value'])
                await expect(page.locator('.value-chip').filter(has_text=str(difference)).first).to_be_visible()
            return {'snapshot':snapshot,'state':state}
        async def source_windows():
            found=[]
            for geo in ('AT','HU'):
                difference=Decimal(oracle[(geo,'2014')]['value'])-Decimal(oracle[(geo,'2010')]['value'])
                await page.locator('.value-chip').filter(has_text=str(difference)).first.click()
                panel=page.get_by_role('dialog',name='Evidence inspector');await expect(panel).to_be_visible()
                await expect(panel.get_by_role('link',name='Publisher source')).to_have_count(2)
                for _ in range(2):
                    async with page.expect_response(lambda r:'/window?' in r.url) as pending:
                        await panel.get_by_role('button',name='Open stored copy',exact=True).first.click()
                    response=await pending.value;assert response.ok
                    value=await response.json();target=value['target'];window=value['window'];assert window
                    assert target['artifact_sha']==annual['sha256'] and window['source_hash']==annual['sha256']
                    meta=await (await page.request.get(base_url+'/api/evidence/'+target['evidence_id']+'?run_id='+target['run_id'])).json()
                    cap=next(c for c in meta['captures'] if c['fetch_id']==target['fetch_id'] and c['reading_id']==target['reading_id'])
                    assert cap['selector'] and target['reading_id'] and target['fetch_id']
                    focus=window['focus'];lexeme=window['rows'][focus['r']][focus['c']]
                    assert Decimal(lexeme) in {Decimal(oracle[(geo,y)]['value']) for y in ('2010','2014')}
                    found.append(value)
                for link in await panel.get_by_role('link',name='Publisher source').all():
                    assert urlparse(await link.get_attribute('href')).hostname=='ec.europa.eu'
                await page.get_by_role('button',name='Close evidence inspector').click()
            assert len({v['target']['evidence_id'] for v in found})==4
            return found
        async def source():
            assert 'comparison' in reports and records['comparison']['status']=='pass'
            windows.extend(await source_windows());return {'windows':windows}
        async def lookup():
            snapshot=await ask('lookup');answer=parts(snapshot,'data-answer')[-1]
            assert parts(snapshot,'data-run')[-1]['status']=='completed' and answer['answerType']=='key_number'
            await expect(page.locator('.value-chip').filter(has_text=oracle[('AT','2014')]['value'])).to_be_visible()
            assert len(answer['claims'])==1
            return {'snapshot':snapshot,'state':saved_state(project)}
        async def edit():
            assert records['comparison']['status']=='pass'
            await page.goto(reports['comparison']['url']);await page.locator('.tile-title').first.click()
            before=saved_state(project);await page.get_by_label('Ask a follow-up').fill(specs['edit_undo']['prompt'])
            await page.get_by_role('button',name='Send question').click()
            await expect(page.locator('.tile .version').first).to_have_text('v2',timeout=90000)
            snapshot=await snap();assert parts(snapshot,'data-run')[-1]['status']=='completed'
            indexed=saved_state(project);verify_result_rows(indexed['results'],oracle,indexed=True)
            widget=parts(snapshot,'data-widget')[-1]['widgetId']
            await page.get_by_role('button',name='Undo turn',exact=True).click()
            await expect(page.locator('.tile .version').first).to_have_text('v3',timeout=30000)
            after=saved_state(project);versions=[v for v in after['versions'] if v['widget_id']==widget]
            assert [v['version'] for v in versions]==[1,2,3]
            for key in ('spec_hash','data_hash','metadata_hash'): assert versions[0][key]==versions[-1][key]
            reports['comparison']['snapshot']=await snap()
            return {'before':before,'indexed':indexed,'after':after,'snapshot':reports['comparison']['snapshot']}
        async def partial():
            snapshot=await ask('partial');state=saved_state(project)
            verify_result_rows(state['results'],oracle,partial=True)
            assert parts(snapshot,'data-coverage') or parts(snapshot,'data-answer')[-1].get('limitations')
            return {'snapshot':snapshot,'state':state}
        async def refusal():
            snapshot=await ask('refusal');assert parts(snapshot,'data-run')[-1]['status']=='refused'
            assert not parts(snapshot,'data-answer')[-1]['claims'] and not parts(snapshot,'data-widget')
            return {'snapshot':snapshot}
        async def recover(restart):
            nonlocal context,page
            assert windows and 'comparison' in reports
            baseline=saved_state(project);ledger=ledger_snapshot(project)
            if restart:
                await context.close()
                await asyncio.to_thread(subprocess.run,['docker','restart',project+'-api-1',project+'-web-1'],check=True,capture_output=True,timeout=120)
                end=time.monotonic()+120
                while time.monotonic()<end:
                    health=await asyncio.to_thread(subprocess.check_output,['docker','inspect','--format','{{.State.Health.Status}}',project+'-api-1',project+'-web-1'],text=True)
                    if health.split()==['healthy','healthy']:break
                    await asyncio.sleep(.5)
                else:raise TimeoutError('API/web health deadline')
                context=await browser.new_context();page=await context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
            for saved in reports.values():
                await page.goto(saved['url']);await page.reload()
                await expect(page.locator('.run-status').last).to_be_visible(timeout=30000)
                assert await snap()==saved['snapshot']
            await page.goto(reports['comparison']['url']);reopened=await source_windows()
            assert reopened==windows
            current=saved_state(project);after_ledger=ledger_snapshot(project)
            assert_recovery(baseline,current,len(ledger['calls']),len(after_ledger['calls']))
            return {'before':baseline,'after':current,'windows':reopened,'ledger_before':ledger,'ledger_after':after_ledger}
        try:
            config=await (await page.request.get(base_url+'/api/configuration')).json()
            assert config['model']=='gpt-6-luna' and not config.get('model_notice'), 'not the authorized live profile'
            for key,action in [('comparison',comparison),('source',source),('lookup',lookup),('edit_undo',edit),
                               ('partial',partial),('refusal',refusal),('reload',lambda:recover(False)),('restart',lambda:recover(True))]:
                await case(key,action)
        finally:
            atomic_json(out/'console.json',errors);atomic_json(out/'requests.json',requests)
            atomic_json(out/'reports.json',reports);atomic_json(out/'source-windows.json',windows)
            atomic_json(out/'screenshots.json',screens);atomic_json(out/'live-cases.json',list(records.values()))
            atomic_json(out/'ledger-after.json',ledger_snapshot(project))
            await browser.close()
    for capture in captures: assert digest(raw/Storage.key(capture['sha256']))==capture['sha256']
    return list(records.values())
