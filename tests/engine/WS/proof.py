"""Dedicated b-web-search Docker/system proof. Never owns the demo or shared DB."""
import argparse
import asyncio
from datetime import UTC,datetime,timedelta
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import httpx
import psycopg
from psycopg.types.json import Jsonb

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from infra.containers.platform_ops import migrate

DSN='postgresql://postgres@127.0.0.1:55503/railway'
URL='http://localhost:3503'


def sql(db,name,c,p):return db.execute('SELECT '+name+'(%s,%s)',(Jsonb(c),Jsonb(p))).fetchone()[0]


def seed(db,*,query='Austria rail freight decline 2009',campaign_credits=50):
    c=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
        user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
    policy=json.loads((ROOT/'config/roles.yaml').read_text())['external_search']
    policy['provider']='tavily'
    policy['providers']['tavily']['campaign_credits']=campaign_credits
    sql(db,'ops.web_policy_set',c,policy)
    boot=sql(db,'conv.stream_bootstrap',c,dict(client_request_id=str(uuid4()),title='Synthetic web system proof'))
    req=boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Why did rail freight change?'),selection=[],answer_to=None)
    admission=db.execute('SELECT conv.stream_admit(%s,%s,%s)',(Jsonb(c),Jsonb(req),datetime.now(UTC)+timedelta(seconds=45))).fetchone()[0]
    if not query.startswith('fixture:'):
        # Production explanation loop and SQL calculator over labelled synthetic
        # fixture cells. This proves the offer hook and unchanged checked numbers.
        from tests.engine.RL.explanation_fixtures import FixturePorts,pin
        from railway_engine.runtime.loop.service import Loop
        from railway_engine.api.stream.explanation_display import resolve_explanation_display
        import time
        ports=FixturePorts(db);ports.api=db
        request=req|dict(message=dict(id=str(uuid4()),text='Why did freight in Austria fall in 2009?'),selection=[pin(ports.widgets[0])])
        async def explain():
            return [e async for e in Loop(ports).run(c['workspace_id'],boot['conversation_id'],request,
                context=admission['context'],cancel=asyncio.Event(),deadline=time.monotonic()+45)]
        events=asyncio.run(explain());answer=next(e['data'] for e in events if e['type']=='data-answer')
        assert len(answer['claims'])==4 and ports.model_calls==0
        offer_id=next(a['ref'] for a in answer['next_actions'] if a['kind']=='search_web')
        offer=db.execute('SELECT offer_id::text,answer_hash FROM conv.web_offer WHERE offer_id=%s',(offer_id,)).fetchone()
        offer=dict(offer_id=offer[0],answer_hash=offer[1])
        display=resolve_explanation_display(answer,lambda h:ports.results[h],None,[],None)
    else:
        answer=dict(status='partial',reason=None,answer_type='passage',claims=[],verdicts=[],coverage=[dict(scope='Stored material',state='not_covered',detail='Synthetic empty corpus; no supporting passages held.',fetch_candidates=[])],widget_refs=[],limitations=['Synthetic system fixture; not a historical finding.'],question=None,next_actions=[])
        public=dict(query=query,preferred_domains=['ec.europa.eu','railwaygazette.com'],start_date=None,end_date=None)
        offer=sql(db,'conv.web_offer_put',admission['context'],dict(source_run_id=admission['run_id'],answer=answer,query=public,numbers_checked=True,retrieval_ok=True,passage_count=0,coverage_state='not_covered'))
        answer['next_actions']=[dict(kind='search_web',label='Search the web',ref=offer['offer_id'])]
        display=dict(claims=[])
    db.execute('SELECT conv.stream_append(%s,%s,%s)',(Jsonb(admission['context']),Jsonb(dict(type='data-answer',part_id='a:'+admission['run_id'],data=answer)),Jsonb(display)))
    from railway_engine.runtime.lifecycle import terminal
    db.execute('SELECT conv.stream_finish(%s,%s)',(Jsonb(admission['context']),Jsonb(terminal(admission['run_id'],'partial','answered'))))
    from railway_engine.api.stream.projection import client_part
    client_answer=client_part(dict(seq=1,type='data-answer',part_id='a:'+admission['run_id'],data=answer))['data']
    return c|boot|dict(offer_id=offer['offer_id'],offer_version=1,client_request_id=str(uuid4()),source_run_id=admission['run_id'],answer_hash=offer['answer_hash'],client_answer=client_answer,display=display)


def setup(out, *, upgrade=False):
    upgrade_evidence = None
    if upgrade:
        from infra.containers.test_support import migrate_test_prefix
        entries = json.loads((ROOT/'contracts/migrations.json').read_text())['migrations']
        index = next(i for i, e in enumerate(entries) if e['file'].endswith('_web_search.sql'))
        migrate_test_prefix(DSN, entries[index-1]['file'])
        with psycopg.connect(DSN) as db:
            before = db.execute('SELECT count(*) FROM app.workspace').fetchone()[0]
            assert db.execute("SELECT to_regclass('conv.web_offer')").fetchone()[0] is None
        upgrade_evidence = dict(from_migration=entries[index-1]['file'], existing_workspaces=before)
    migrate(ROOT,DSN)
    with psycopg.connect(DSN,autocommit=True) as db:
        for name,roles in [('ws_web',['rail_web_executor']),('ws_api',['app_rw','rail_result_reader']),('ws_agent',['rail_agent_writer','rail_result_reader'])]:
            db.execute('CREATE ROLE '+name+' LOGIN INHERIT')
            for role in roles:db.execute('GRANT '+role+' TO '+name+' WITH INHERIT TRUE')
        fixture = seed(db)
        if upgrade_evidence:
            assert db.execute('SELECT count(*) FROM app.workspace').fetchone()[0] == before
            assert db.execute("SELECT has_function_privilege('ws_web','ops.web_reserve(jsonb,jsonb)','execute')").fetchone()[0]
            assert not db.execute("SELECT has_table_privilege('ws_web','conv.web_offer','select')").fetchone()[0]
            assert not db.execute("SELECT has_function_privilege('ws_api','ops.web_reserve(jsonb,jsonb)','execute')").fetchone()[0]
            upgrade_evidence.update(upgrade='pass', isolated_grants='pass', postgres_major=int(db.execute('SHOW server_version_num').fetchone()[0])//10000)
            (out/'migration-upgrade.json').write_text(json.dumps(upgrade_evidence,indent=2)+'\n')
        return fixture


async def browser_proof(fixture,out):
    from playwright.async_api import async_playwright
    console=[];posts=[]
    async with async_playwright() as pw:
        paths=sorted((Path.home()/'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell'))
        browser=await pw.chromium.launch(headless=True,executable_path=str(paths[-1]))
        page=await browser.new_page(viewport={'width':1100,'height':900})
        page.on('pageerror',lambda e:console.append(str(e)))
        page.on('request',lambda r:posts.append(r.url) if r.method=='POST' else None)
        try:
            await page.goto(URL);button=page.get_by_role('button',name='Search the web',exact=True)
            await button.wait_for();await page.wait_for_function("!Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Search the web').disabled")
            assert not posts
            before=await page.locator('[aria-label="Assistant answer"]').inner_text()
            numbers=await page.locator('.value-chip').all_text_contents()
            assert len(numbers)==4,numbers
            await button.click();await page.get_by_role('heading',name='Live web leads — not stored evidence').wait_for()
            await page.get_by_role('button',name='Keep',exact=True).first.click()
            await page.get_by_text('Saved reference; capture pending.',exact=True).wait_for()
            await page.reload();await page.get_by_text('Saved reference; capture pending.',exact=True).wait_for()
            assert len([p for p in posts if p.endswith('/api/web-search')])==1
            assert len([p for p in posts if p.endswith('/api/web-search/keep')])==1
            assert not console,console
            assert await page.locator('.value-chip').all_text_contents()==numbers
            marker=Path.home()/'t9/README.md'
            assert marker.is_file(), 'T9 required for visual evidence'
            screenshot=Path.home()/'t9/<user>/data/RAILWAY/b-web-search/browser.png'
            screenshot.parent.mkdir(parents=True,exist_ok=True)
            await page.screenshot(path=str(screenshot),full_page=True)
            data=dict(search_posts=1,keep_posts=1,reopened_pending=True,checked_numbers=numbers,numbers_unchanged=True,console_errors=console,parent_before=before,visible_after=await page.locator('body').inner_text())
            (out/'browser.json').write_text(json.dumps(data,indent=2)+'\n')
        finally:await browser.close()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--case',choices=['migration','recorded','isolation','browser','live','cleanup','all'],required=True)
    parser.add_argument('--out',type=Path,required=True);parser.add_argument('--max-search-credits',type=int,default=0)
    args=parser.parse_args();out=args.out.resolve();out.mkdir(parents=True,exist_ok=True)
    scratch=Path.home()/'.cache/agents/web-search/b-web-search';scratch.mkdir(parents=True,exist_ok=True)
    images=subprocess.check_output(['docker','image','ls','--format','{{.Repository}}:{{.Tag}}'],text=True).splitlines()
    runtime=next(i for i in images if i.startswith('b-demo-runtime:inputs-'))
    env={k:v for k,v in os.environ.items() if not k.startswith(('RAIL_','WS_','COMPOSE_'))}
    env.update(WS_RUNTIME_IMAGE=runtime,WS_PROOF_SCRATCH=str(scratch),WS_MODE='recorded')
    synthetic=scratch/'synthetic-search.txt';synthetic.write_text('TAVILY_KEY=synthetic-web-proof-canary\n')
    env['WS_SEARCH_ENV_FILE']=str(synthetic)
    if args.case=='live':
        if args.max_search_credits!=2:raise ValueError('Live proof requires exactly the authorized two-credit cap')
        if (out/'live-attempt.json').exists():raise ValueError('Live attempt already recorded; never retry uncertain billing')
        env.update(WS_MODE='live',WS_SEARCH_ENV_FILE=os.environ.get('RAIL_HOSTED_ENV_FILE','<home>/orca/workspaces/railway-bigdata/main/local.env'))
    compose=['docker','compose','--env-file','/dev/null','-p','b-web-search','-f',str(ROOT/'infra/containers/compose.web-search.test.yaml')]
    def run(*cmd):
        r=subprocess.run(compose+list(cmd),env=env,text=True,capture_output=True)
        (out/(args.case+'-compose.txt')).open('a').write(r.stdout+r.stderr)
        if r.returncode:
            if args.case!='live':
                logs=subprocess.run(compose+['logs','--no-color','--tail','80'],env=env,text=True,capture_output=True)
                (out/(args.case+'-failure-logs.txt')).write_text((logs.stdout+logs.stderr).replace('synthetic-web-proof-canary','[synthetic canary]'))
            raise RuntimeError('Owned compose command failed; see evidence')
        return r.stdout
    if args.case=='cleanup':
        run('down','--volumes','--remove-orphans');return
    try:
        run('up','-d','--no-build','--wait','database')
        fixture=setup(out,upgrade=args.case in ('migration','all'))
        migration=next((ROOT/'db/migrations').glob('*_web_search.sql')).relative_to(ROOT).as_posix()
        sources=[migration,'src/railway_engine/tools/web/provider.py',
            'src/railway_engine/tools/web/service.py','src/railway_engine/tools/web/ledger.py',
            'src/railway_engine/runtime/loop/explanation.py','web/src/conversation/cards/WebSearch.tsx',
            'src/railway_engine/tools/web/skill.py','config/skills/web-search/skill.yaml','config/skills/versions.json',
            'contracts/digest.json','tests/engine/WS/proof.py','infra/containers/compose.web-search.test.yaml']
        (out/(args.case+'-head-pins.json')).write_text(json.dumps(dict(
            head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
            runtime_image=runtime, source_sha256={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in sources}),indent=2)+'\n')
        if args.case=='live':
            with psycopg.connect(DSN,autocommit=True) as db:fixture=seed(db,campaign_credits=2)
        (scratch/'fixture.json').write_text(json.dumps(fixture))
        subprocess.run([str(ROOT/'web/node_modules/.bin/esbuild'),str(ROOT/'web/src/stream/web-search.proof.tsx'),'--bundle','--minify','--platform=browser','--define:process.env.NODE_ENV="production"','--outfile='+str(scratch/'proof.js')],cwd=ROOT/'web',check=True,capture_output=True)
        run('up','-d','--no-build','--wait','rail-web','api')
        request={k:fixture[k] for k in ('conversation_id','report_id','offer_id','offer_version','client_request_id')}
        with httpx.Client(base_url=URL,timeout=30,trust_env=False,headers={'origin':URL}) as client:
            with psycopg.connect(DSN) as db:before_health=db.execute('SELECT count(*) FROM ops.external_call').fetchone()[0]
            for _ in range(3):
                health=client.get('/api/web-search/offers/'+fixture['offer_id'],params={k:fixture[k] for k in ('conversation_id','report_id')})
                assert health.status_code==200
            with psycopg.connect(DSN) as db:after_health=db.execute('SELECT count(*) FROM ops.external_call').fetchone()[0]
            assert before_health==after_health
            if args.case in ('browser','all'):asyncio.run(browser_proof(fixture,out))
            elif args.case in ('recorded','live'):
                if args.case=='live':(out/'live-attempt.json').write_text(json.dumps(dict(authorized_credits=2,request=request),indent=2)+'\n')
                response=client.post('/api/web-search',json=request)
                (out/(args.case+'-response.json')).write_text(json.dumps(response.json(),indent=2)+'\n')
                assert response.status_code==200,response.status_code
                receipt=response.json()
                assert receipt['usage']['reported_credits'] is not None and receipt['usage']['reported_credits']<=2,receipt['status']
                if args.case=='live':assert receipt['status'] in ('ok','empty','partial') and receipt['error'] is None,receipt['status']
                assert client.post('/api/web-search',json=request).json()==receipt
            if args.case in ('recorded','all'):
                cases=[]
                for mode,status in [('empty','empty'),('error','provider_error'),('timeout','timeout')]:
                    with psycopg.connect(DSN,autocommit=True) as db:f=seed(db,query='fixture:'+mode)
                    body={k:f[k] for k in request}
                    r=client.post('/api/web-search',json=body);assert r.status_code==200 and r.json()['status']==status,r.text
                    cases.append(dict(case=mode,receipt=r.json()))
                (out/'recorded-cases.json').write_text(json.dumps(cases,indent=2)+'\n')
                env['WS_MODE']='missing-key'
                run('up','-d','--no-build','--force-recreate','--wait','rail-web')
                with psycopg.connect(DSN,autocommit=True) as db:f=seed(db)
                missing=client.post('/api/web-search',json={k:f[k] for k in request}).json()
                assert missing['status']=='blocked' and missing['usage']['reported_credits']==0
                with psycopg.connect(DSN,autocommit=True) as db:f=seed(db,campaign_credits=8)
                capped=client.post('/api/web-search',json={k:f[k] for k in request})
                assert capped.status_code==409 and capped.json()['error']['code']=='BUDGET_REACHED'
                (out/'recorded-limits.json').write_text(json.dumps(dict(missing_key=missing,ceiling=capped.json()),indent=2)+'\n')
            if args.case in ('isolation','all'):
                config=json.loads(run('config','--format','json'))
                for name,s in config['services'].items():
                    mounts=[m.get('target') for m in s.get('volumes',[])]
                    assert ('/run/railway/search.env' in mounts)==(name=='rail-web')
                logs=run('logs','--no-color');assert 'synthetic-web-proof-canary' not in logs
                (out/'isolation.json').write_text(json.dumps(dict(search_mount_only='rail-web',canary_in_logs=False,health_ledger_delta=after_health-before_health))+'\n')
        with psycopg.connect(DSN) as db:
            ledger=db.execute('SELECT jsonb_build_object(\'attempt_id\',e.attempt_id,\'reserved_credits\',e.reserved_credits,\'dispatch_commit_at\',e.dispatch_commit_at,\'receipt\',r.receipt) FROM ops.external_call e LEFT JOIN ops.external_call_result r USING(workspace_id,attempt_id) ORDER BY e.dispatch_commit_at').fetchall()
            (out/(args.case+'-ledger.json')).write_text(json.dumps([r[0] for r in ledger],indent=2)+'\n')
            models=db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0];assert models==0
            parent=db.execute("SELECT serve._digest((event->'data')-'next_actions') FROM conv.stream_event WHERE run_id=%s AND event->>'type'='data-answer'",(fixture['source_run_id'],)).fetchone()[0]
            assert parent==fixture['answer_hash']
            (out/(args.case+'-invariants.json')).write_text(json.dumps(dict(model_call_delta=models,parent_answer_hash=parent,parent_unchanged=True))+'\n')
        (out/(args.case+'-result.txt')).write_text(args.case+' PASS\n')
        print(args.case+' PASS')
    finally:
        try:
            with psycopg.connect(DSN) as db:
                rows=db.execute('SELECT r.receipt FROM ops.external_call_result r ORDER BY r.created_at').fetchall()
                (out/(args.case+'-terminal-ledger.json')).write_text(json.dumps([r[0] for r in rows],indent=2)+'\n')
        except psycopg.Error:pass
        run('down','--volumes','--remove-orphans')
        for command in (['ps','-aq'],['network','ls','-q'],['volume','ls','-q']):
            remaining=subprocess.check_output(['docker',*command,'--filter','label=com.docker.compose.project=b-web-search'],text=True).strip()
            assert not remaining,command
        (out/(args.case+'-cleanup.txt')).write_text('Owned containers, network and volume removed.\n')


if __name__=='__main__':main()
