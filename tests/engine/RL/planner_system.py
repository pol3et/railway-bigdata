"""Private Docker HTTP/SSE proof. Only outbound model transport is scripted.

This records mechanics and scoped receipts, never language quality or live proof.
The driver borrows a verified image read-only and owns project b-ag2-planner.
"""
import argparse
import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))


def save(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str)+'\n')


def prepare(url,data,out):
    from tests.engine.EA.agentic_system import module
    from infra.containers.platform_ops import migrate
    from railway_engine.catalogue.reference import accept_reference
    from railway_engine.models.composition import scripted_profile,profile_identity,identity_sha256
    from datetime import UTC,datetime
    from tests.engine.AP.ports_fixtures import publish_demo_cells
    from railway_engine.ask.wire import planning_schema_sha256
    import psycopg
    from psycopg import sql
    migrate(ROOT,url)
    with psycopg.connect(url,autocommit=True) as db:
        roles={'eval_api':['rail_agent_writer','rail_result_reader','app_rw'],
            'eval_evidence':['rail_stats_reader','rail_catalog_reader','rail_record_reader','rail_document_reader','rail_result_reader','rail_result_writer','rail_step_runner'],
            'eval_workspace':['rail_widget_writer','rail_result_reader','rail_step_runner']}
        for role,members in roles.items():
            db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT').format(sql.Identifier(role)))
            for member in members:db.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(member),sql.Identifier(role)))
        helpers=module('planner_k','db/tests/K/helpers.py');helpers.publish_sources(db,data)
        accept_reference(db,**helpers.actor(db))
        source=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
        save(data/'fixture-bindings.json',dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
            user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0])))
        profile=scripted_profile()
        db.execute("INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from) VALUES(%s,%s,'planner-synthetic',0,0,0,0,'SYNTHETIC strict transport; no hosted calls',now())",(profile.name,profile.model_id))
        publication=[publish_demo_cells(db,rank=False),publish_demo_cells(db,rank=True)]
    record=dict(profile_identity(profile),schema_version=2,identity_sha256=identity_sha256(profile),qualified_at=datetime.now(UTC).isoformat(),
        outcomes=dict(tool_calling=True,named_tool_choice=True,forced_final=True,forced_route=True,usage_fields=True,
            forced_plan=True,input_token_upper_bound=262144,concurrency=1),measurements=[],planning_schema_sha256=planning_schema_sha256(),
        limitation='Controlled strict transport fixture, not live model qualification.')
    save(out/'scripted-qualification.json',record)
    save(out/'demo-publications.json',publication)
    return source


def inside(out):
    import httpx
    import psycopg
    import uvicorn
    from railway_engine.api.stream.http import create_app
    from railway_engine.api.stream.store import Store
    from railway_engine.calculations.contracts import validator
    from railway_engine.evaluation.agentic.transport import ScriptedTransport
    from railway_engine.runtime.loop import ports
    from railway_engine.runtime.loop.service import run_turn
    from tests.engine.RL.planner_support import encode_ask
    from psycopg.types.json import Jsonb
    from tests.engine.AP.fixtures import ask,Q1,Q2
    QUESTION='rail passenger kilometres AT 2010-2014'
    def percent_ask():
        value=ask(2)
        value.update(geos=[{'id':'AT','from':{'heard':'AT'}}],geo_set=None,highlight=[],
            period={'from':'2010','to':'2014','origin':{'heard':'2010-2014'}},
            steps=[{'op':'change.pct','from':'2010','to':'2014','by':'geo'}],
            outputs=[{'show':'series'},{'show':'step','step':0}])
        return value

    bindings=json.loads(Path(os.environ['RAIL_EVAL_BINDINGS_PATH']).read_text())
    store=Store(os.environ['RAIL_API_DATABASE_URL'],os.environ['RAIL_AGENT_DATABASE_URL'],
        bindings['workspace_id'],bindings['user_id'])
    transcripts={};observations=[];gateway_opens=[];summary=[];contexts={}
    original=ports.Gateway
    original_statistics=ports.Ports._statistics_call
    async def traced_statistics(self,fn,*args,**kwargs):
        # Controlled private-stack diagnostics retain the original SQL error
        # before the public boundary correctly replaces it with a safe code.
        def traced(*args,**kwargs):
            try:return fn(*args,**kwargs)
            except BaseException:
                import traceback
                with (out/'controlled-statistics-errors.txt').open('a') as log:log.write(traceback.format_exc())
                raise
        return await original_statistics(self,traced,*args,**kwargs)
    ports.Ports._statistics_call=traced_statistics

    @contextmanager
    def transport(steps):
        class FixtureGateway(original):
            def __init__(self,*args,**kwargs):
                gateway_opens.append(True)
                super().__init__(*args,**kwargs,transport=ScriptedTransport(steps),interactive_window=False)
            def complete(self,*args,**kwargs):
                try:return super().complete(*args,**kwargs)
                except BaseException:
                    import traceback
                    with (out/'controlled-gateway-errors.txt').open('a') as log:log.write(traceback.format_exc())
                    raise
        ports.Gateway=FixtureGateway
        try:yield
        finally:ports.Gateway=original

    async def entry(workspace_id,conversation_id,message,**kwargs):
        key=message['client_request_id']
        contexts[kwargs['context']['agent_run_id']]=kwargs['context']
        with transport(transcripts.get(key,[])):
            async for event in run_turn(workspace_id,conversation_id,message,
                    observation_sink=observations.append,**kwargs):yield event

    origin='http://localhost:3494'
    server=uvicorn.Server(uvicorn.Config(create_app(store,entry,origin=origin),host='0.0.0.0',port=3494,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    deadline=time.monotonic()+15
    while not server.started:
        if time.monotonic()>deadline:raise RuntimeError('HTTP server failed to start')
        time.sleep(.05)

    with httpx.Client(base_url='http://127.0.0.1:3494',headers={'origin':origin},timeout=60,trust_env=False) as client, \
            psycopg.connect(os.environ['RAIL_EVAL_DATABASE_URL'],autocommit=True) as db:
        def post(path,value):
            response=client.post(path,json=value)
            assert response.status_code==200,(path,response.status_code,response.text)
            return response
        boot=post('/api/conversations',dict(client_request_id=str(uuid4()),title='Planner scripted Docker proof')).json()
        boot={key:boot[key] for key in ('conversation_id','report_id')}
        def message(text=None,action=None,selection=None):
            value=boot|dict(client_request_id=str(uuid4()),message=None if text is None else dict(id=str(uuid4()),text=text),
                selection=selection or [],answer_to=None)
            if action is not None:value['action']=action
            return value
        def steps(value):
            return [dict(name='catalogue_search',arguments={'lookups':[{'kind':'metric','text':value['measures'][0]['metric']}]}),
                dict(name='submit_plan',arguments=dict(ask=encode_ask(value),patch=None,base_ref=None))]
        def execute(name,request,script,expected,model_calls):
            transcripts[request['client_request_id']]=script
            before=len(observations);opens=len(gateway_opens)
            response=post('/api/chat',request)
            run=response.headers['x-run-id']
            saved=store.read(run)['events'];events=[entry['event'] for entry in saved]
            save(out/(name+'-raw.json'),dict(run_id=run,events=events,observation=observations[before:]))
            assert '[DONE]' in response.text and not store.read(run)['active']
            assert events[-1]['type']=='data-run' and events[-1]['data']['status'] in expected,(name,events)
            assert len(observations)==before+1,(name,observations[before:])
            record=observations[-1];validator('schema/agentic-observation.schema.json').validate(record)
            receipts=db.execute('SELECT eval.agentic_receipts(%s)',(Jsonb(contexts[run]),)).fetchone()[0]
            rows=receipts['attempts']
            assert len(rows)==model_calls,(name,rows)
            if model_calls:
                assert receipts['complete'] and all(row['role_label']=='analyst' and row['settled_micro_usd'] is not None for row in rows),(name,rows)
            else:assert len(gateway_opens)==opens,(name,'gateway initialized for data-only action')
            replay=client.get('/api/runs/'+run+'/events')
            assert replay.status_code==200 and replay.text==response.text,(name,'SSE replay differs')
            replayed=post('/api/chat',request)
            assert replayed.headers['x-run-id']==run and replayed.text==response.text
            assert len(observations)==before+1 and len(gateway_opens)==opens+(1 if model_calls else 0)
            save(out/(name+'.json'),dict(run_id=run,request=request,events=events,observation=record,model_receipts=rows))
            summary.append(dict(scenario=name,status=events[-1]['data']['status'],model_calls=len(rows),observation_count=1,replay='identical'))
            return events,record
        # These are explicit fixture interpretations, not a model-language claim.
        first=ask(1);first['steps']=[];first['outputs']=[{'show':'series'}]
        events,record=execute('demo-1',message(Q1),steps(first),{'partial'},2)
        assert record['pipeline']['period_from']=='2010' and record['pipeline']['period_to']=='2015'
        assert any(c['heard']=='hungurary' and c['id']=='HU' for c in record['pipeline']['corrections'])
        assert any(m['geo']=='HU' and m['period']=='2015' for m in record['pipeline']['coverage']['missing'])
        old_action=next(e['data']['items'][0]['action'] for e in events if e['type']=='data-suggestions' and e['data']['items'])
        events2,rank=execute('demo-2',message(Q2),steps(ask(2)),{'completed','partial'},2)
        assert rank['pipeline']['highlight']==['AT']
        assert rank['pipeline']['set_proof'] and rank['pipeline']['set_proof']['members']
        percent,computed=execute('percent',message(QUESTION),steps(percent_ask()),{'completed'},2)
        assert computed['pipeline']['steps'][0]['op']=='change.pct'
        widgets=[e['data'] for e in percent if e['type']=='data-widget']
        assert widgets and computed['cells']
        for widget in (widgets[0],widgets[-1]):
            for evidence in widget['render_tables']['main'][0]['evidence_ids']:
                inspected=client.get('/api/evidence/'+evidence,params={'run_id':computed['agent_run_id']})
                assert inspected.status_code==200 and inspected.json()['captures'],inspected.text
        # Source reads and why-subject inference on each newly created native
        # and derived widget use genuine source handles and the private MCPs.
        for index,widget in enumerate((widgets[0],widgets[-1])):
            path='/api/widgets/'+widget['widget_id']
            full=client.get(path,params=boot).json()
            assert full['ok'],full
            data=full['widget']
            pin=dict(kind='widget',widget_id=widget['widget_id'],version=data['version'],render_hash=full['interaction']['render_hash'],
                row_ids=[],keys={},range=None,column=None,passage_id=None,char_span=None)
            why,why_record=execute('why-'+str(index),message('Why did this change from 2010 to 2014?',selection=[pin]),[],{'completed','partial'},0)
            assert any(e['type']=='data-answer' and e['data']['claims'] for e in why),(why,why_record)
        # The normal selected-widget controls and undo retain their version fence.
        widget=widgets[0];path='/api/widgets/'+widget['widget_id']
        full=client.get(path,params=boot).json()
        edit=boot|dict(client_request_id=str(uuid4()),base_version=full['widget']['version'],render_hash=full['interaction']['render_hash'],
            kind='view',preset='table',base_period=None)
        changed=post(path+'/edits',edit).json();assert changed['ok'],changed
        full=client.get(path,params=boot).json()
        undo=boot|dict(client_request_id=str(uuid4()),base_version=full['widget']['version'],render_hash=full['interaction']['render_hash'],scope='call')
        reverted=post(path+'/undo',undo).json();assert reverted['ok'],reverted
        save(out/'widget-edit-undo.json',dict(changed=changed,reverted=reverted))
        # Setup outage is visible. An older answer's stored chip remains data-only.
        qualification=os.environ['RAIL_MODEL_QUALIFICATION']
        os.environ['RAIL_MODEL_QUALIFICATION']='/missing/controlled-outage.json'
        try:
            outage=message(QUESTION);before=len(observations);opens=len(gateway_opens)
            response=post('/api/chat',outage);run=response.headers['x-run-id']
            unavailable=[x['event'] for x in store.read(run)['events']]
            assert unavailable[-1]['data']['status']=='failed' and any(e['type']=='data-progress' and e['data']['status']=='failed'
                and 'analysis model is unavailable' in e['data']['label'] for e in unavailable),unavailable
            assert len(observations)==before+1 and len(gateway_opens)==opens
            assert db.execute('SELECT eval.agentic_receipts(%s)',(Jsonb(contexts[run]),)).fetchone()[0]['attempts']==[]
            save(out/'outage.json',dict(events=unavailable,observation=observations[-1]))
            execute('older-chip-during-outage',message(action=old_action),[],{'completed','partial'},0)
        finally:os.environ['RAIL_MODEL_QUALIFICATION']=qualification
        snapshot=client.get('/api/reports/'+boot['report_id']).json()
        assert len(snapshot['parts'])>len(widgets)
        save(out/'report-reopen.json',snapshot)
    server.should_exit=True;thread.join(timeout=15);assert not thread.is_alive()
    save(out/'system-summary.json',dict(scenarios=summary,http=True,sse_replay=True,non_superuser=True,
        model_transport='scripted strict calls; real gateway/ledger/raw storage',hosted_calls=0,
        limitation='Mechanics only. Live quality, browser and fresh-volume release proof deferred.'))
    print(json.dumps(dict(system='passed',scenarios=len(summary),hosted_calls=0)))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--inside',action='store_true')
    parser.add_argument('--project',choices=('b-ag2-planner','b-ag2-harden'),default='b-ag2-planner')
    parser.add_argument('--database-port',type=int,default=55494)
    parser.add_argument('--http-port',type=int,default=3494,help='0 keeps HTTP inside the private stack')
    args=parser.parse_args()
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=True)
    if args.inside:inside(out);return
    marker=Path.home()/'railway-data/README.md'
    assert marker.is_file(),'T9 marker missing'
    from infra.containers.image_sets import inspect_image,_verify
    image=inspect_image('b-demo-runtime:inputs-d81dd553b71a8e0b543f211e67f725bc73d9dc4da18c99c338cdd36d95d11eb6')
    assert image is not None,'Verified runtime image is required'
    labels=image['labels'];_verify(image,'runtime',labels['io.railway.input-sha256'],labels['io.railway.platform'])
    command=['docker','run','--rm','--network','none','--entrypoint','python',image['id'],'-c',
        'import pathlib,hashlib,json;print(json.dumps({n:hashlib.sha256(pathlib.Path("/app",n).read_bytes()).hexdigest() for n in ("uv.lock","pyproject.toml")}))']
    pins={n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in ('uv.lock','pyproject.toml')}
    assert json.loads(subprocess.check_output(command,text=True))==pins,'Runtime dependency bytes differ'
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    save(out/'identity.json',dict(image=image['id'],dependency_sha256=pins,head=head,read_only_source_overlay=True,project=args.project))
    data=Path.home()/'railway-data'/args.project/('system-'+uuid4().hex);data.mkdir(parents=True)
    env=dict(os.environ,RAIL_EVAL_ROOT=str(ROOT),RAIL_EVAL_OUT=str(out),RAIL_EVAL_DATA=str(data),
        RAIL_EVAL_T9_MARKER=str(marker),RAIL_EVAL_IMAGE=image['id'])
    # Reuse the merged private-stack shape with planner-only project and ports.
    import yaml
    compose=yaml.safe_load((ROOT/'tests/engine/EA/compose.agentic.yaml').read_text())
    compose['name']=args.project
    compose['services']['database']['ports']=[f'127.0.0.1:{args.database_port}:5432']
    compose['services']['database']['command']=['postgres','-c','max_parallel_workers_per_gather=0','-c','max_parallel_maintenance_workers=0']
    compose['services']['runner']['command']=['python','tests/engine/RL/planner_system.py','--inside','--out','/evidence']
    compose['services']['runner']['ports']=[f'127.0.0.1:{args.http_port}:3494'] if args.http_port else []
    for service in ('runner','rail-evidence','rail-workspace'):
        compose['services'][service]['read_only']=True
        compose['services'][service]['tmpfs']=['/tmp:size=128m']
    config=out/'compose.planner.json';save(config,compose)
    base=['docker','compose','--env-file',os.devnull,'-f',str(config),'-p',args.project]
    with (out/'docker.txt').open('w') as log:
        def run(*argv):subprocess.run(base+list(argv),env=env,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
        try:
            run('up','-d','--wait','--pull','never','database')
            env['RAIL_EVAL_SOURCE_ID']=prepare(f'postgresql://postgres@127.0.0.1:{args.database_port}/rail_agentic',data,out)
            run('up','-d','--wait','--pull','never','rail-evidence','rail-workspace')
            run('run','--rm','--no-deps','--service-ports','runner')
        finally:
            run('down','--volumes','--remove-orphans')
            shutil.rmtree(data)
    print((out/'system-summary.json').read_text())


if __name__=='__main__':main()
