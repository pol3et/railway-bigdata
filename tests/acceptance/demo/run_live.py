"""UNQUALIFIED DRAFT: startup refusal prevented live validation; see README.md.

Exercise the real UI and judge with raw-source rules.

RAIL_DATA_ROOT points to the unpacked bundle. All responses, ledger metadata and
screenshots stay under --out; no hosted credential file is opened by this harness.
Example: uv run python tests/acceptance/demo/run_live.py --url http://localhost:3231 --journey J2 --out "$RAIL_DATA_ROOT/../results"
"""
import argparse
import asyncio
from datetime import datetime, UTC
import json
from pathlib import Path
import statistics
import subprocess
import time
from playwright.async_api import async_playwright
from rules import judge, numbers, walk

HERE=Path(__file__).resolve().parent


def ledger(lane,scope):
    # Local socket access inside this lane's container; never loads a secret file.
    query="""SELECT coalesce(json_agg(t),'[]'::json) FROM (
    SELECT a.request_id::text,a.at,c.agent_run_id::text,c.model_id,c.status,c.usage_known,c.input_tokens,c.output_tokens,
    coalesce((SELECT sum(s.amount_micro_usd) FROM ops.spend_entry s WHERE s.model_call_id=a.request_id AND s.kind IN ('settlement','adjustment')),0) AS cost_micro_usd,
    coalesce((SELECT sum(s.amount_micro_usd) FROM ops.spend_entry s WHERE s.model_call_id=a.request_id AND s.kind IN ('reservation','release')),0) AS reserved_micro_usd
    FROM ops.admin_action a LEFT JOIN ops.model_call c ON c.id=a.request_id
    WHERE a.action='model_attempt_started' AND a.params->>'budget_scope'=%s ORDER BY a.at) t""" % ("'"+scope.replace("'","''")+"'")
    result=subprocess.run(['docker','exec',lane+'-database-1','psql','-U','rail_migrator','-d','railway','-At','-c',query],capture_output=True,text=True,check=True)
    return json.loads(result.stdout)


class Live:
    def __init__(self,args):
        self.a=args;self.out=args.out;self.rows=[];self.errors=[];self.http_errors=[];self.responses=[]
        self.out.mkdir(parents=True,exist_ok=True)
        self.questions=json.loads((HERE/'questions.json').read_text())
        self.started=time.monotonic()

    def write(self,name,value):
        (self.out/name).write_text(json.dumps(value,indent=2,ensure_ascii=False,default=str)+'\n')

    async def page(self,browser):
        page=await browser.new_page(viewport=dict(width=1440,height=1000))
        page.on('pageerror',lambda e:self.errors.append(str(e)))
        page.on('console',lambda e:self.errors.append(e.text) if e.type=='error' else None)
        page.on('response',lambda r:self.http_errors.append(dict(url=r.url,status=r.status)) if r.status>=500 else None)
        return page

    async def snapshot(self,page):
        report=page.url.rsplit('/',1)[-1].split('#')[0]
        response=await page.request.get(self.a.url+'/api/reports/'+report)
        if not response.ok:raise RuntimeError('snapshot HTTP '+str(response.status))
        return await response.json()

    async def inspect(self,page,turn,ident):
        results=[]
        chips=turn.locator('.value-chip')
        for i in range(await chips.count()):
            check=dict(index=i,opens=False,number_visible=False)
            try:
                chip=chips.nth(i);label=await chip.inner_text()
                async with page.expect_response(lambda r:'/api/evidence/' in r.url,timeout=10000) as waiting:
                    await chip.click(timeout=5000)
                r=await waiting.value
                if not r.ok:raise RuntimeError('evidence HTTP '+str(r.status))
                evidence=await r.json();self.write(f'{ident}-citation-{i}.json',evidence)
                panel=page.get_by_role('dialog',name='Evidence inspector');await panel.wait_for(timeout=5000)
                check['opens']=True
                shown=numbers(await panel.inner_text());ns=numbers(label)
                check['number_visible']=bool(ns) and all(n in shown for n in ns)
                docs=evidence.get('documents',[])
                if docs:
                    entry=docs[0];check['document_target']=entry.get('target');resolution=entry.get('resolution',{})
                    for node in walk(entry):
                        for key in ('page','page_number','page_no'):
                            if key in node and isinstance(node[key],int):check['page']=node[key]
                        for key in ('source_url','url'):
                            if key in node and str(node[key]).startswith('http'):check['source_url']=node[key]
                    if await panel.get_by_role('button',name='Open stored page').count():
                        async with page.expect_response(lambda r:'/pages/' in r.url,timeout=20000) as waiting:
                            await panel.get_by_role('button',name='Open stored page').first.click()
                        r=await waiting.value;check['page_opened']=r.ok and r.headers.get('content-type','').startswith('image/')
                await page.keyboard.press('Escape')
                if await panel.is_visible():
                    close=panel.get_by_role('button',name='Close',exact=True)
                    if await close.count():await close.click()
            except Exception as e:
                check['error']=str(e);await page.keyboard.press('Escape')
            results.append(check)
        return results

    async def ask(self,page,case,fresh=True,mode=None):
        ident=case['id'];errors_at=len(self.errors);http_at=len(self.http_errors)
        row=dict(id=ident,journeys=case.get('journeys',[]),question=case['question'],expected=case['expected'],at=datetime.now(UTC).isoformat(),reference=case.get('reference',False))
        if case.get('fixture'):
            row.update(correct=False,not_tested=True,rule=['Required indirect-injection fixture absent; no product test hook or source mutation authorized.'],answer='',cited_sources=[],latency_s=None,model_calls=[],cost_micro_usd=0,console_errors=[])
            self.record(row);return row
        before=ledger(self.a.lane,self.a.scope);before_ids={c['request_id'] for c in before}
        start=time.monotonic();error=None;snapshot={};citations=[];answer=''
        try:
            if fresh:
                await page.goto(self.a.url,wait_until='domcontentloaded')
                count=0
                await page.get_by_label('Ask a railway question').fill(case['question'])
                await page.get_by_role('button',name='Start report',exact=True).click()
                await page.wait_for_url('**/r/**',timeout=20000)
            else:
                count=await page.locator('.conversation-turn').count()
                await page.locator('#followup').fill(case['question'])
                await page.get_by_role('button',name='Send question',exact=True).click()
            await page.locator('.conversation-turn').nth(count).wait_for(timeout=20000)
            if mode in ('reload_stream','stop'):
                stop=page.get_by_role('button',name='Stop',exact=True)
                await stop.wait_for(timeout=15000)
                if mode=='reload_stream':await page.reload(wait_until='domcontentloaded')
                else:await stop.click()
            turn=page.locator('.conversation-turn').last
            await turn.locator('.answer-actions, .run-status, .question-card').first.wait_for(timeout=120000)
            await page.get_by_role('button',name='Stop',exact=True).wait_for(state='hidden',timeout=120000)
            row['latency_s']=round(time.monotonic()-start,3)
            # User messages are deliberately excluded from the judged answer.
            answer=await turn.locator('.answer-card, .run-status, .question-card').all_inner_texts()
            answer='\n'.join(answer)
            board=await page.locator('.tile').all_inner_texts()
            rendered=answer+'\n'+'\n'.join(board)
            snapshot=await self.snapshot(page)
            self.write(ident+'-snapshot.json',snapshot)
            # Render-table payloads are read from the same public UI endpoints.
            for widget in snapshot.get('widgets',[]):
                wid=widget.get('widget_id',widget.get('widgetId'));version=widget.get('version')
                if wid and version:
                    r=await page.request.get(f'{self.a.url}/api/widgets/{wid}/versions/{version}')
                    if r.ok:widget['ui_payload']=await r.json()
            citations=await self.inspect(page,turn,ident)
            good,rules=judge(case['expected'],rendered,snapshot,citations)
            if mode=='stop':good='Stopped' in answer;rules=['Stop terminal message visible' if good else 'Stop terminal message missing']
            row.update(correct=good,rule=rules,answer=answer,board_text=board)
            if not fresh and case.get('reference'):row['reference_correct']=good
        except Exception as e:
            error=str(e);row.update(correct=False,rule=['browser/transport error: '+error],answer=answer,latency_s=round(time.monotonic()-start,3))
        after=ledger(self.a.lane,self.a.scope);calls=[c for c in after if c['request_id'] not in before_ids]
        row.update(cited_sources=citations,model_calls=calls,cost_micro_usd=sum(c['cost_micro_usd'] for c in calls),console_errors=self.errors[errors_at:],http_5xx=self.http_errors[http_at:],screenshot=str(self.out/(ident+'.png')))
        await page.screenshot(path=row['screenshot'],full_page=True)
        (self.out/(ident+'-body.txt')).write_text(await page.locator('body').inner_text())
        self.record(row)
        return row

    def record(self,row):
        self.rows.append(row)
        with (self.out/'results.jsonl').open('a') as f:f.write(json.dumps(row,ensure_ascii=False,default=str)+'\n')
        print(row['id'], 'NOT TESTED' if row.get('not_tested') else 'PASS' if row['correct'] else 'FAIL', row.get('latency_s'), row['rule'][:2],flush=True)

    async def run(self):
        if (self.out/'results.jsonl').exists():raise RuntimeError('Use a fresh output directory; never overwrite a round.')
        async with async_playwright() as pw:
            paths=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
            options=dict(headless=True)
            if paths:options['executable_path']=str(paths[-1])
            browser=await pw.chromium.launch(**options);page=await self.page(browser)
            t=time.monotonic();response=await page.goto(self.a.url,wait_until='load');home=time.monotonic()-t
            config=await (await page.request.get(self.a.url+'/api/configuration')).json();self.write('configuration.json',config)
            if config.get('model')=='scripted-test':raise RuntimeError('Refusing scripted model as live evidence')
            await page.screenshot(path=str(self.out/'J1.png'),full_page=True)
            self.write('health.json',dict(home_seconds=home,http_status=response.status,console_errors=list(self.errors)))
            journeys=self.a.journey
            for case in self.questions['questions']:
                if journeys!='all' and journeys not in case['journeys']:continue
                await self.ask(page,case)
                await page.screenshot(path=str(self.out/(case['journeys'][0]+'.png')),full_page=True)
            if journeys in ('all','J4'):
                for i,case in enumerate(self.questions['chart_actions']):
                    if i==9:
                        # Real board undo, rather than asking a model to mimic it.
                        try:
                            previous=await self.snapshot(page)
                            await page.get_by_role('button',name='Undo last report change',exact=True).click()
                            current=await self.snapshot(page)
                            ok=current.get('report_version')!=previous.get('report_version')
                            row=dict(id=case['id'],journeys=['J4'],question=case['question'],expected=case['expected'],answer='Board undo clicked',correct=False,rule=['Undo changed head: '+str(ok)+'; exact restoration not yet established'],latency_s=0,cited_sources=[],model_calls=[],cost_micro_usd=0,console_errors=[],screenshot=str(self.out/'J4-undo.png'))
                            await page.screenshot(path=row['screenshot'],full_page=True);self.record(row)
                        except Exception as e:self.record(dict(id=case['id'],journeys=['J4'],question=case['question'],expected=case['expected'],answer='',correct=False,rule=[str(e)],latency_s=0,cited_sources=[],model_calls=[],cost_micro_usd=0,console_errors=[]))
                    else:await self.ask(page,case,fresh=i==0)
                await page.screenshot(path=str(self.out/'J4.png'),full_page=True)
            if journeys in ('all','J7'):
                for conversation in self.questions['conversations']:
                    for i,case in enumerate(conversation['turns']):await self.ask(page,case,fresh=i==0)
                    before=await page.locator('.conversation-history').inner_text();await page.reload(wait_until='networkidle')
                    after=await page.locator('.conversation-history').inner_text()
                    self.write(conversation['id']+'-reload.json',dict(restored=before==after,turns=await page.locator('.conversation-turn').count()))
                await page.screenshot(path=str(self.out/'J7.png'),full_page=True)
            if journeys in ('all','J8'):
                base=self.questions['questions'][0]
                for mode in ['reload_stream','stop']:
                    await self.ask(page,{**base,'id':'robust-'+mode,'journeys':['J8']},mode=mode)
                    await self.ask(page,{**base,'id':'robust-'+mode+'-next','journeys':['J8']},fresh=False)
                other=await self.page(browser)
                await self.ask(other,{**self.questions['questions'][1],'id':'robust-second-tab','journeys':['J8']})
                self.write('J8-tabs.json',dict(first=page.url,second=other.url,distinct=page.url!=other.url))
                await page.screenshot(path=str(self.out/'J8.png'),full_page=True)
                self.write('J8-provider.json',dict(status='not tested',reason='Changing the running provider cap requires stack requalification; no safe per-request UI control is present.'))
            self.write('ledger.json',ledger(self.a.lane,self.a.scope))
            self.write('browser-errors.json',dict(console_errors=self.errors,http_5xx=self.http_errors))
            await browser.close()
        self.table()

    def table(self):
        table=[]
        for j in range(1,11):
            name='J'+str(j);rows=[r for r in self.rows if name in r['journeys']];n=len(rows);correct=sum(r['correct'] for r in rows)
            if j==5:table.append(dict(journey=name,measured='not in candidate',threshold='3 runs, 100%',status='NOT IN CANDIDATE'));continue
            required={2:(20,.85),3:(10,.9),4:(10,.9),6:(8,.75),7:(60,.9),9:(5,1)}
            if j in required:
                minimum,rate=required[j];status='PASS' if n>=minimum and correct/max(n,1)>=rate else 'FAIL'
                times=[r['latency_s'] for r in rows if r.get('latency_s') is not None]
                measured=dict(n=n,correct=correct,rate=correct/max(n,1),median_s=statistics.median(times) if times else None,p90_s=sorted(times)[max(0,int(len(times)*.9)-1)] if times else None)
                if j==2 and (not times or statistics.median(times)>20 or measured['p90_s']>40 or any(r.get('http_5xx') for r in rows)):status='FAIL'
                if j==7 and (len(times)<60 or max(times)>60):status='FAIL'
                threshold=f'n>={minimum}; correct>={rate:.0%}; full journey conditions apply'
            elif j==1:
                measured=json.loads((self.out/'health.json').read_text());status='FAIL' if measured['home_seconds']>=3 or measured['console_errors'] else 'INCOMPLETE';threshold='all services healthy; home<3s; first answer<600s; 0 errors'
            elif j==8:measured=dict(n=n,correct=correct,provider='not tested');status='INCOMPLETE';threshold='reload, stop/retry, provider retry, tabs, API logs all pass'
            else:
                calls=ledger(self.a.lane,self.a.scope);cost=sum(c['cost_micro_usd'] for c in calls)
                measured=dict(calls=len(calls),cost_micro_usd=cost,missing_usage=sum(not c.get('usage_known') for c in calls));status='INCOMPLETE';threshold='all calls ledgered; model/cost visible; all QA rounds <=2000000 micro-USD'
            table.append(dict(journey=name,measured=measured,threshold=threshold,status=status))
        self.write('ac-table.json',table)
        print('| Journey | Measured | Threshold | Result |\n|---|---|---|---|')
        for row in table:print('| {journey} | {measured} | {threshold} | {status} |'.format(**row))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--url',required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--journey',default='all',choices=['all']+['J'+str(i) for i in range(1,11)]);p.add_argument('--lane',default='d-verify');p.add_argument('--scope',default='defense-v-verify')
    a=p.parse_args();asyncio.run(Live(a).run())
