"""HTTP edit/control/restart proof on the lane's owned Docker stack."""
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import sys
from uuid import uuid4
import httpx
import psycopg
from railway_engine.api.stream.bootstrap import provision
from railway_engine.models.composition import scripted_profile, profile_identity, identity_sha256
from tests.engine.BE.live_fixture import publish_catalogue, saved_widget, request
from tests.engine.ES.fixtures import publish_synthetic
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions

OUT=Path('/evidence'); DATA=Path('/lane')

def write(name,value):
    (OUT/name).write_text(json.dumps(value,indent=2,default=str)+'\n')

def admin(): return psycopg.connect(os.environ['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True)

def seed_report(db):
    from psycopg.types.json import Jsonb
    from railway_engine.db.serving import ServingStore
    from railway_engine.tools.evidence.snapshot import freeze
    from railway_engine.tools.evidence.service import EvidenceTools
    from tests.engine.TF.fixtures import context, next_call
    from tests.engine.BE.live_fixture import expiry, query_args
    from tests.engine.ES.fixtures import selection
    actor=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
        user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
    boot=db.execute('SELECT conv.stream_bootstrap(%s,%s)',(Jsonb(actor),Jsonb(dict(client_request_id=str(uuid4()),title='SYNTHETIC ES report')))).fetchone()[0]
    c=context(db,conversation_id=boot['conversation_id'])
    mh=freeze(db,c,expires_at=expiry());c=next_call(db,c,'stats_query',2)
    result=EvidenceTools(db,manifest_handle=mh,expires_at=expiry()).call('stats_query',query_args(['HU','AT']) | dict(period_to='2012'),c)
    assert result['ok'],result
    c=next_call(db,c,'render_widget',3)
    result=WorkspaceTools(WidgetVersions(db),manifest_handle=mh,expires_at=expiry()).call('render_widget',dict(handle=result['handle'],preset='line',title=None),c)
    assert result['ok'],result
    full=WorkspaceTools(WidgetVersions(db)).read(c,result['data']['widget_id'])
    ServingStore(db).finish_run(c,c['agent_run_id'],dict(status='completed'))
    return dict(context=c,selection=selection(full)[0],report_id=boot['report_id'])

def setup():
    from infra.containers.platform_ops import migrate
    migrate(Path('/app'),os.environ['RAIL_MIGRATOR_DATABASE_URL'])
    provision(dict(os.environ))
    with admin() as db:
        publish_catalogue(db,DATA/'public')
        publish_synthetic(db,DATA/'synthetic')
        seeds={}
        for name in ('wrong','omit','normal'):
            seeds[name]=seed_report(db)
        seed=seeds['wrong']['context']
        model_source=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
        (DATA/'seed.json').write_text(json.dumps(dict(workspace_id=seed['workspace_id'],user_id=seed['user_id'],model_source_id=model_source,cases=seeds)))
    profile=scripted_profile()
    qualification=dict(schema_version=2,**profile_identity(profile),identity_sha256=identity_sha256(profile),qualified_at=datetime.now(UTC).isoformat(),
        outcomes=dict(tool_calling=True,named_tool_choice=True,forced_final=True,forced_route=True,usage_fields=True,input_token_upper_bound=262144,concurrency=1),
        measurements=[],limitation='SYNTHETIC ES transport; zero hosted calls')
    (DATA/'scripted-qualification.json').write_text(json.dumps(qualification))
    (DATA/'scenario.json').write_text(json.dumps({'scenario':'wrong'}))
    print('Setup: migrated owned database, non-superuser roles, synthetic HU/AT/EU fixtures, zero hosted calls.')


def run(stage):
    seed=json.loads((DATA/'seed.json').read_text());cases=seed['cases']
    checks=json.loads((OUT/'checks.json').read_text()) if stage=='after-restart' else dict(commit=os.environ['RAIL_ES_COMMIT'],fixture='SYNTHETIC ES HU/AT/EU 2010–2014',hosted_calls=0)
    requests=json.loads((OUT/'requests.json').read_text()) if stage=='after-restart' else []
    last_terminal={}
    checks.setdefault('http_terminal_contract',True)
    checks.setdefault('web_widget_reads',True)
    versions=json.loads((OUT/'versions.json').read_text()) if stage=='after-restart' else {}
    def checkpoint():
        write('versions.json',versions);write('checks.json',checks)
    with httpx.Client(base_url='http://web:3000',headers={'origin':'http://localhost:3480'},timeout=40,trust_env=False) as client:
        def chat(name,text,*,answer_to=None):
            (DATA/'scenario.json').write_text(json.dumps({'scenario':name}))
            case=cases[name]
            body=request(case['context'],text,selection=[] if answer_to else [case['selection']],answer_to=answer_to)
            body['report_id']=case['report_id']
            requests.append(body);write('requests.json',requests)
            response=client.post('/api/chat',json=body)
            assert response.status_code==200,(response.status_code,response.text[:1000])
            events=[]
            for line in response.text.splitlines():
                if line.startswith('data: ') and line!='data: [DONE]':
                    item=json.loads(line[6:])
                    if item.get('type','').startswith('data-'): events.append(item)
            with (OUT/'events.ndjson').open('a') as f:
                for item in events: f.write(json.dumps(item)+'\n')
            nonlocal last_terminal
            if events and events[-1]['type']=='data-run':
                last_terminal=events[-1]['data']
            else:
                # Record the real failure, then exercise unaffected saved-state
                # and control assertions. Never substitute this for HTTP proof.
                checks['http_terminal_contract']=False
                with admin() as db:
                    rows=db.execute("SELECT event FROM conv.stream_event WHERE run_id=%s AND event->>'type'='data-run' ORDER BY seq DESC",(response.headers['x-run-id'],)).fetchall()
                assert rows,[(e['type'],e['data'].get('status')) for e in events]
                raw=rows[0][0]
                with (OUT/'invalid-terminal.ndjson').open('a') as f:f.write(json.dumps(raw)+'\n')
                last_terminal=dict(status=raw['data']['status'],finishReason=raw['data']['finish_reason'])
            return events
        def read(name,version=None):
            case=cases[name];params=dict(conversation_id=case['context']['conversation_id'],report_id=case['report_id'])
            if version is not None: params['version']=version
            response=client.get('/api/widgets/'+case['selection']['widget_id'],params=params)
            if response.status_code != 200:
                checks['web_widget_reads']=False
                diagnostic=httpx.get('http://api:8000/api/widgets/'+case['selection']['widget_id'],params=params,timeout=40,trust_env=False)
                write('read-failure.json',dict(case=name,web_status=response.status_code,
                    web_body=response.text[:1000],api_status=diagnostic.status_code,api_body=diagnostic.text[:1000]))
                # Diagnose the same read under the real workspace role; do not
                # repair or substitute its result for a failed HTTP assertion.
                from railway_engine.api.stream.store import Store
                from railway_engine.api.stream.widget_actions import WidgetActions
                store=Store(os.environ['RAIL_API_DATABASE_URL'],os.environ['RAIL_AGENT_DATABASE_URL'],seed['workspace_id'],seed['user_id'])
                with psycopg.connect(os.environ['RAIL_WORKSPACE_DATABASE_URL'],autocommit=True,options='') as db:
                    WidgetActions(db).read(store.action_context(case['context']['conversation_id']),case['selection']['widget_id'],case['report_id'],version)
                # Continue independent checks only when the actual API read
                # succeeds. The failed web check still fails final acceptance.
                if diagnostic.status_code==200:return diagnostic.json()
            assert response.status_code==200,response.text
            return response.json()
        def terminal(events):return last_terminal
        if stage=='before-restart':
            events=chat('wrong','Index to 2010')
            assert terminal(events)['finishReason']=='REQUEST_SCOPE_MISMATCH',[(e['type'],e['data'].get('status')) for e in events]
            assert read('wrong')['widget']['version']==1
            checks['wrong_base_no_version']=True
            checkpoint()
            events=chat('omit','Index to 2010 and show estimates')
            assert terminal(events)['status']=='partial' and terminal(events)['finishReason']=='EDIT_INCOMPLETE',[(e['type'],e['data'].get('status')) for e in events]
            assert read('omit')['widget']['version']==2
            checks['omission_explicit_partial']=True
            checkpoint()
            events=chat('normal','Index to 2010; show estimates; add published EU total')
            assert next(e['data']['status'] for e in events if e['type']=='data-answer')=='completed',[(e['type'],e['data'].get('status')) for e in events]
            normal=read('normal');assert normal['widget']['version']==4
            versions['normal']=normal
            checks['all_three_saved']=True
            checkpoint()
            with admin() as db:
                publish_synthetic(db,DATA/'synthetic',suppressed=True)
                cases['choice']=seed_report(db)
            (DATA/'seed.json').write_text(json.dumps(seed))
            events=chat('choice','Index both to 2010, add the EU average, and show which years are estimates.')
            assert next(e['data']['status'] for e in events if e['type']=='data-answer')=='needs_input',[(e['type'],e['data'].get('status')) for e in events]
            assert read('choice')['widget']['version']==3
            qid=next(e['data']['questionId'] for e in events if e['type']=='data-question')
            (DATA/'question.json').write_text(json.dumps({'question_id':qid}))
            versions['choice-v3']=read('choice')
            checks['question_keeps_two_edits']=True
            checkpoint()
        else:
            qid=json.loads((DATA/'question.json').read_text())['question_id']
            events=chat('choice','published_eu',answer_to=qid)
            assert terminal(events)['status']=='partial' and terminal(events)['finishReason']=='BASE_MISSING',[(e['type'],e['data'].get('status')) for e in events]
            current=read('choice');assert current['widget']['version']==3
            assert current['widget']['spec']==versions['choice-v3']['widget']['spec']
            checks['restart_suppressed_base_keeps_v3']=True
            checkpoint()
            case=cases['choice'];path='/api/widgets/'+case['selection']['widget_id']
            base=dict(conversation_id=case['context']['conversation_id'],report_id=case['report_id'],client_request_id=str(uuid4()),base_version=3,render_hash=current['interaction']['render_hash'])
            changed=client.post(path+'/edits',json=base|dict(kind='base_period',preset=None,base_period='2011'))
            assert changed.status_code==200,changed.text
            assert changed.json()['widget']['version']==4
            current=read('choice')
            undo=client.post(path+'/undo',json=base|dict(client_request_id=str(uuid4()),base_version=4,render_hash=current['interaction']['render_hash'],scope='turn'))
            assert undo.status_code==409 and undo.json()['error']['code']=='DEPENDENT_ITEMS',undo.text
            checks['intervening_control_blocks_turn_undo']=True
            checkpoint()
            undo=client.post(path+'/undo',json=base|dict(client_request_id=str(uuid4()),base_version=4,render_hash=current['interaction']['render_hash'],scope='call'))
            assert undo.status_code==200,undo.text
            assert undo.json()['widget']['version']==5
            restored=read('choice')
            original=versions['choice-v3']['widget']['spec']['steps']
            assert restored['widget']['spec']['steps']==original
            assert read('choice',3)['interaction']['render_hash']==versions['choice-v3']['interaction']['render_hash']
            checks['direct_control_call_undo_and_historical_hash']=True
            versions['choice-v5']=restored
        checkpoint()
        print(json.dumps(checks,sort_keys=True))
        if stage=='after-restart':
            assert checks['web_widget_reads'], 'The web widget-read route failed; see read-failure.json'
            assert checks['http_terminal_contract'], 'Owner blocker: duplicate widget IDs in lifecycle/finalizer terminal events'

if __name__=='__main__':
    if sys.argv[1]=='setup':
        (DATA/'public').mkdir(parents=True,exist_ok=True)
        setup()
    else:run(sys.argv[1])
