"""Private HTTP/SSE routing proof with real SQL/MCP and scripted model transport.

These are synthetic mechanics, not measured language quality or live proof.
"""
import argparse
import asyncio
from contextlib import contextmanager
from copy import deepcopy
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
    from tests.engine.EA.agentic_system import prepare as prepare_fixtures
    from tests.engine.AP.ports_fixtures import publish_demo_cells
    from railway_engine.ask.wire import planning_schema_sha256
    from railway_engine.runtime.routing.model import routing_schema_sha256
    import psycopg
    from psycopg.types.json import Jsonb
    from railway_engine.models.settings import load_settings
    source=prepare_fixtures(url,data,out)
    with psycopg.connect(url,autocommit=True) as db:
        workspace=db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]
        # The shared fixture seeds eval.case settings, while this proof drives
        # ordinary router/analyst/final roles through the public chat entry.
        db.execute("INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,reason,result) "
            "VALUES(%s,'set_policy','model_policy','gateway',%s,%s,'SYNTHETIC ordinary routing system policy','{}')",
            (workspace,str(uuid4()),Jsonb(load_settings().data)))
        # Fixture-only audit seam: the eval role intentionally cannot SELECT
        # conv tables. Keep its durable-chain assertion scoped to the caller.
        db.execute("""CREATE FUNCTION eval.route_system_chain(c jsonb) RETURNS jsonb
            LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
            DECLARE value jsonb;
            BEGIN
              PERFORM serve._context(c);
              SELECT a.route_plans INTO value FROM conv.agent_run a
                JOIN conv.conversation cv ON cv.id=a.conversation_id AND cv.workspace_id=a.workspace_id
                WHERE a.id=(c->>'agent_run_id')::uuid AND a.workspace_id=(c->>'workspace_id')::uuid
                  AND a.conversation_id=(c->>'conversation_id')::uuid AND cv.created_by=(c->>'user_id')::uuid;
              IF NOT FOUND THEN RAISE EXCEPTION 'unavailable route audit' USING ERRCODE='42501'; END IF;
              RETURN value;
            END $$""")
        db.execute('REVOKE ALL ON FUNCTION eval.route_system_chain(jsonb) FROM PUBLIC')
        db.execute('GRANT EXECUTE ON FUNCTION eval.route_system_chain(jsonb) TO rail_eval_runner')
        save(out/'publications.json',[publish_demo_cells(db,rank=False),publish_demo_cells(db,rank=True)])
    path=out/'scripted-qualification.json';record=json.loads(path.read_text())
    record['outcomes']['forced_plan']=True
    record.update(planning_schema_sha256=planning_schema_sha256(),routing_schema_sha256=routing_schema_sha256())
    save(path,record)
    return source


def inside(out):
    import httpx
    import psycopg
    from psycopg.types.json import Jsonb
    import uvicorn
    from railway_engine.api.stream.http import create_app
    from railway_engine.api.stream.store import Store
    from railway_engine.calculations.contracts import validator
    from railway_engine.evaluation.agentic.transport import ScriptedTransport
    from railway_engine.runtime.loop import ports
    from railway_engine.runtime.loop.service import run_turn
    from tests.engine.RL.planner_support import encode_ask
    from tests.engine.AP.fixtures import ask,Q1
    bindings=json.loads(Path(os.environ['RAIL_EVAL_BINDINGS_PATH']).read_text())
    store=Store(os.environ['RAIL_API_DATABASE_URL'],os.environ['RAIL_AGENT_DATABASE_URL'],
                bindings['workspace_id'],bindings['user_id'])
    transcripts={};observations=[];contexts={};opens=[];results=[]
    original=ports.Gateway
    @contextmanager
    def transport(steps):
        class Controlled(original):
            def __init__(self,*args,**kwargs):
                opens.append(True)
                super().__init__(*args,**kwargs,transport=ScriptedTransport(steps),interactive_window=False)
            def complete(self,*args,**kwargs):
                try:
                    return super().complete(*args,**kwargs)
                except Exception as exc:
                    # Dedicated synthetic transport: retain the sanitized
                    # gateway cause chain for failed system admission.
                    chain=[]
                    current=exc
                    while current is not None:
                        chain.append(dict(type=type(current).__name__,message=str(current)))
                        current=current.__cause__
                    save(out/'gateway-error.json',chain)
                    raise
        ports.Gateway=Controlled
        try: yield
        finally: ports.Gateway=original
    async def entry(workspace,conversation,message,**kwargs):
        contexts[kwargs['context']['agent_run_id']]=kwargs['context']
        with transport(transcripts.get(message['client_request_id'],[])):
            async for event in run_turn(workspace,conversation,message,observation_sink=observations.append,**kwargs):
                yield event
    origin='http://localhost:3506'
    server=uvicorn.Server(uvicorn.Config(create_app(store,entry,origin=origin),host='0.0.0.0',port=3506,log_level='warning'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    limit=time.monotonic()+15
    while not server.started:
        if time.monotonic()>limit: raise RuntimeError('HTTP server did not start')
        time.sleep(.02)
    try:
        with httpx.Client(base_url='http://127.0.0.1:3506',headers={'origin':origin},timeout=60,trust_env=False) as client, \
                psycopg.connect(os.environ['RAIL_EVAL_DATABASE_URL'],autocommit=True) as db:
            def post(path,value):
                response=client.post(path,json=value)
                assert response.status_code==200,(path,response.status_code,response.text)
                return response
            boot=post('/api/conversations',dict(client_request_id=str(uuid4()),title='Scripted routing proof')).json()
            boot={key:boot[key] for key in ('conversation_id','report_id')}
            def message(text=None,selection=None,action=None):
                value=boot|dict(client_request_id=str(uuid4()),message=None if text is None else dict(id=str(uuid4()),text=text),
                                selection=selection or [],answer_to=None)
                if action is not None:value['action']=action
                return value
            def route(skill,*,second=None,lookups=None):
                return dict(name='route_decision',arguments=dict(skill_id=skill,second_choice=second,lookups=lookups or []))
            def execute(name,request,script,skill,statuses):
                transcripts[request['client_request_id']]=script
                before=len(observations);opened=len(opens)
                response=post('/api/chat',request);run=response.headers['x-run-id']
                events=[row['event'] for row in store.read(run)['events']]
                save(out/(name+'-raw.json'),dict(run_id=run,events=events,observations=observations[before:]))
                assert '[DONE]' in response.text and not store.read(run)['active']
                assert events[-1]['type']=='data-run' and events[-1]['data']['status'] in statuses,(name,events)
                assert sum(e['type']=='data-run' for e in events)==1
                assert len(observations)==before+1,(name,observations[before:])
                observation=observations[-1];validator('schema/agentic-observation.schema.json').validate(observation)
                assert observation['events']==events
                receipts=db.execute('SELECT eval.agentic_receipts(%s)',(Jsonb(contexts[run]),)).fetchone()[0]
                # Every actual transport call has a settled ledger receipt.
                assert receipts['complete'] and len(receipts['attempts'])==len(observation['model_calls'])
                chain=db.execute('SELECT eval.route_system_chain(%s)',(Jsonb(contexts[run]),)).fetchone()[0]
                if skill:
                    assert chain[0]['skill_id']==skill and chain[0]['selected_by']=='model',(name,chain)
                    assert receipts['attempts'][0]['role_label']=='router'
                    assert observation['phases'][0]['phase']=='route'
                else:
                    assert not receipts['attempts'] and len(opens)==opened
                replay=client.get('/api/runs/'+run+'/events')
                assert replay.status_code==200 and replay.text==response.text
                assert post('/api/chat',request).text==response.text and len(observations)==before+1
                result=dict(scenario=name,run_id=run,events=events,observation=observation,route_chain=chain,ledger=receipts,
                            wall_ms=events[-1]['data']['latency_ms'])
                save(out/(name+'.json'),result);results.append(result)
                return events
            value=ask(1);value['steps']=[];value['outputs']=[{'show':'series'}]
            events=execute('statistics',message(Q1),[route('statistics',second='refusal',lookups=[dict(text='passengers',kind='metric')]),
                dict(name='submit_plan',arguments=dict(ask=encode_ask(value),patch=None,base_ref=None))], 'statistics',{'partial'})
            planned=results[-1]['observation']['pipeline']
            assert planned['period_from']=='2010' and planned['period_to']=='2015'
            assert any(c['heard']=='hungurary' and c['id']=='HU' for c in planned['corrections'])
            assert any(m['geo']=='HU' and m['period']=='2015' for m in planned['coverage']['missing'])
            widget=next(e['data'] for e in events if e['type']=='data-widget')
            old_action=next(e['data']['items'][0]['action'] for e in events if e['type']=='data-suggestions' and e['data']['items'])
            path='/api/widgets/'+widget['widget_id']
            def current():
                full=client.get(path,params=boot).json();assert full['ok'],full
                selected=dict(kind='widget',widget_id=widget['widget_id'],version=full['widget']['version'],render_hash=full['interaction']['render_hash'],
                    row_ids=[],keys={},range=None,column=None,passage_id=None,char_span=None)
                return full,selected
            before,pin=current()
            sources=execute('sources',message('where do these numbers come from?',selection=[pin]),[route('source-inspect')],
                            'source-inspect',{'completed'})
            assert any(e['type']=='data-source' for e in sources)
            assert current()[0]['widget']==before['widget']
            execute('why',message('why did it fall in 2009?',selection=[pin]),[route('explain-change')],
                    'explain-change',{'completed','partial','needs_input','refused'})
            assert current()[0]['widget']==before['widget']
            edit_args=dict(widget_id=widget['widget_id'],position='auto',show=True,field=None,method='index_base',
                           base_period='2010',base_item=None,per=None,scale='100')
            final=dict(status='completed',reason=None,answer_type='widget_change',claims=[],verdicts=[],coverage=[],
                       widget_refs=[],limitations=[],question=None,next_actions=[])
            edits=execute('edit',message('Index to 2010',selection=[pin]),[route('widget-edit'),
                dict(name='step_rescale',arguments=edit_args),dict(name='final_answer',arguments=final)],'widget-edit',{'completed'})
            assert any(e['type']=='data-widget' and e['data']['version']==pin['version']+1 for e in edits)
            changed,current_pin=current()
            undo=execute('undo',message('Undo the last edit',selection=[current_pin]),[route('widget-undo')], 'widget-undo',{'completed'})
            assert any(e['type']=='data-widget' for e in undo)
            restored,restored_pin=current()
            assert restored_pin['version']==current_pin['version']+1
            assert restored_pin['render_hash']!=pin['render_hash']
            def restored_content(rows):
                # Undo creates a new immutable version/render identity. Every
                # numeric cell, source reference and other display field must
                # still match the original table exactly.
                return [dict(row,values={key:value for key,value in row['values'].items()
                    if key not in ('_vw_version','_vw_render_hash')}) for row in rows]
            rows=restored['widget']['render_tables']['main']
            assert restored_content(rows)==restored_content(before['widget']['render_tables']['main'])
            assert all(row['values']['_vw_version']==restored_pin['version']
                and row['values']['_vw_render_hash']==restored_pin['render_hash'] for row in rows)
            # A provider setup outage does not invent a route or debit. The old
            # stored chip still compiles and executes without model setup.
            qualification=os.environ['RAIL_MODEL_QUALIFICATION']
            os.environ['RAIL_MODEL_QUALIFICATION']='/missing/controlled-outage.json'
            try:
                outage=execute('outage',message('What can I research?'),[],None,{'failed'})
                assert outage[-1]['data']['finish_reason']=='MODEL_UNQUALIFIED'
                assert results[-1]['route_chain']==[]
                execute('saved-chip-outage',message(action=old_action),[],None,{'completed','partial','needs_input'})
            finally:os.environ['RAIL_MODEL_QUALIFICATION']=qualification
            reopened=client.get('/api/reports/'+boot['report_id']).json()
            assert reopened['parts']
            save(out/'report-reopen.json',reopened)
    finally:
        server.should_exit=True;thread.join(timeout=15)
        assert not thread.is_alive()
        for filename,key in (('events.jsonl','events'),('observations.jsonl','observation')):
            with (out/filename).open('w') as stream:
                for result in results:stream.write(json.dumps(dict(scenario=result['scenario'],value=result[key]),default=str)+'\n')
        save(out/'route-chain.json',{r['scenario']:r['route_chain'] for r in results})
        save(out/'ledger.json',{r['scenario']:r['ledger'] for r in results})
    summary=dict(system='passed',scenarios=len(results),http=True,sse_replay=True,hosted_calls=0,
                 evidence_kind='Synthetic mechanics; routing quality unmeasured')
    save(out/'assertions.json',summary);print(json.dumps(summary))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--evidence',required=True,type=Path)
    parser.add_argument('--inside',action='store_true');args=parser.parse_args()
    out=args.evidence.resolve();out.mkdir(parents=True,exist_ok=True)
    if args.inside:inside(out);return
    marker=Path.home()/'railway-data/README.md';assert marker.is_file(),'T9 marker missing'
    image=json.loads((out/'images.json').read_text())
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    assert image['head']==head,'Build the current-head image first'
    data=Path.home()/'railway-data/b-ag3-route'/('system-'+uuid4().hex);data.mkdir(parents=True)
    import yaml
    compose=yaml.safe_load((ROOT/'tests/engine/EA/compose.agentic.yaml').read_text())
    compose['name']='b-ag3-route'
    compose['services']['database']['ports']=['127.0.0.1:55506:5432']
    compose['services']['database']['command']=['postgres','-c','max_parallel_workers_per_gather=0']
    compose['services']['runner']['ports']=['127.0.0.1:3506:3506']
    compose['services']['runner']['command']=['python','tests/engine/RL/route_system.py','--inside','--evidence','/evidence']
    # The code is baked into the head-labelled image. Mount only evidence and
    # bulk fixture storage, not another checkout or dependency directory.
    for service in ('runner','rail-evidence','rail-workspace'):
        compose['services'][service]['volumes']=['${RAIL_EVAL_OUT}:/evidence','${RAIL_EVAL_DATA}:/root/railway-data/lane','${RAIL_EVAL_T9_MARKER}:/root/railway-data/README.md:ro']
        compose['services'][service]['read_only']=True
        compose['services'][service]['tmpfs']=['/tmp:size=128m']
    config=out/'compose.route-system.json';save(config,compose)
    env=dict(os.environ,RAIL_EVAL_ROOT=str(ROOT),RAIL_EVAL_OUT=str(out),RAIL_EVAL_DATA=str(data),
             RAIL_EVAL_T9_MARKER=str(marker),RAIL_EVAL_IMAGE=image['image'])
    base=['docker','compose','--env-file',os.devnull,'-f',str(config),'-p','b-ag3-route']
    save(out/'head.json',dict(head=head,image=image['image'],project='b-ag3-route'))
    save(out/'pins.json',image)
    with (out/'system-docker.txt').open('w') as log:
        def run(*argv):subprocess.run(base+list(argv),env=env,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
        try:
            run('down','--remove-orphans')
            run('up','-d','--wait','--pull','never','database')
            env['RAIL_EVAL_SOURCE_ID']=prepare('postgresql://postgres@127.0.0.1:55506/rail_agentic',data,out)
            run('up','-d','--wait','--pull','never','rail-evidence','rail-workspace')
            (out/'health.txt').write_text('database, rail-evidence and rail-workspace healthy via compose --wait\n')
            run('run','--rm','--no-deps','--service-ports','runner')
        finally:
            run('down','--volumes','--remove-orphans')
            shutil.rmtree(data)
            (out/'cleanup.txt').write_text('Owned b-ag3-route system containers/network and T9 system fixture directory removed.\n')


if __name__=='__main__':main()
