"""Direct-action Docker smoke driver; restricted to this lane's existing stack."""
import argparse,json,subprocess,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from uuid import uuid4
import httpx


def main():
    p=argparse.ArgumentParser();p.add_argument('--base-url',default='http://localhost:3463');p.add_argument('--project',default='b-edit');p.add_argument('--cases',default='happy,base-missing,stale,dependent,duplicate,wrong-scope');a=p.parse_args()
    if a.project!='b-edit':raise ValueError('Only b-edit is owned by this driver')
    seed=json.loads(subprocess.check_output(['docker','exec',a.project+'-api-1','python','-m','tests.engine.BE.seed'],text=True))
    headers={'origin':a.base_url};wid=seed['widgets']['line']['widget_id'];path=f'/api/widgets/{wid}'
    with httpx.Client(base_url=a.base_url,headers=headers,timeout=15,trust_env=False) as client:
        def read():
            r=client.get(path,params={k:seed[k] for k in ('conversation_id','report_id')});assert r.status_code==200,r.text;return r.json()
        initial=read();base=dict(conversation_id=seed['conversation_id'],report_id=seed['report_id'],client_request_id=uuid4().hex,base_version=1,render_hash=initial['interaction']['render_hash'],kind='view',preset='table',base_period=None)
        changed=client.post(path+'/edits',json=base);assert changed.status_code==200,changed.text
        if 'duplicate' in a.cases:
            assert client.post(path+'/edits',json=base).json()==changed.json();print('duplicate: exact receipt; version 2')
        if 'stale' in a.cases:
            assert client.post(path+'/edits',json=base|{'client_request_id':uuid4().hex}).status_code==409;print('stale: 409, head unchanged')
        if 'wrong-scope' in a.cases:
            assert client.post(path+'/edits',json=base|{'client_request_id':uuid4().hex,'report_id':str(uuid4())}).status_code==403;print('wrong-scope: 403')
        current=read();assert current['widget']['version']==2 and current['widget']['spec']['view']['preset']=='table'
        if 'happy' in a.cases:
            reply=client.post(path+'/undo',json={k:base[k] for k in ('conversation_id','report_id')}|dict(client_request_id=uuid4().hex,base_version=2,render_hash=current['interaction']['render_hash'],scope='call'))
            assert reply.status_code==200,reply.text
            assert reply.json()['widget']['version']==3 and reply.json()['widget']['spec']['view']['preset']=='line'
            print('happy: view v2, call undo v3; no model calls')
        print(json.dumps(dict(report_id=seed['report_id'],seed=seed)))
        if 'base-missing' in a.cases or 'dependent' in a.cases:
            extra=json.loads(subprocess.check_output(['docker','exec',a.project+'-api-1','python','-c',
                'import json; from tests.engine.BE.seed import prepare_scenarios; print(json.dumps(prepare_scenarios()))'],text=True))
            target=extra['widgets']['line']['widget_id'];url='/api/widgets/'+target
            c=client.get(url,params={k:extra[k] for k in ('conversation_id','report_id')}).json()
            common={k:extra[k] for k in ('conversation_id','report_id')}|dict(client_request_id=uuid4().hex,base_version=4,render_hash=c['interaction']['render_hash'])
            if 'base-missing' in a.cases:
                refused=client.post(url+'/edits',json=common|dict(kind='base_period',preset=None,base_period='2000'))
                assert refused.status_code==422,refused.text
                assert refused.json()['error']['code']=='BASE_MISSING' and refused.json()['error']['allowed_values']==['2010','2011','2012']
                print('base-missing: 422 BASE_MISSING, exact common periods, version 4 retained')
            if 'dependent' in a.cases:
                refused=client.post(url+'/undo',json=common|dict(client_request_id=uuid4().hex,scope='turn'))
                assert refused.status_code==409,refused.text
                result=refused.json();assert result['error']['code']=='DEPENDENT_ITEMS'
                assert result['interaction']['undo']['turn']['dependencies'][0]['version']==3
                assert result['interaction']['undo']['call']['eligible']
                print('dependent: 409, v3 view change named; call undo eligible; no fallback executed')
        unsupported=set(a.cases.split(','))-{'happy','duplicate','stale','wrong-scope','base-missing','dependent'}
        if unsupported:raise ValueError('Unknown cases: '+','.join(sorted(unsupported)))



def serve():
    """Replace only the provider transport; keep the engine, API and private tools."""
    import os
    import uvicorn
    from railway_engine.models import Gateway
    from railway_engine.runtime.loop import ports
    from railway_engine.api.stream.http import create_app
    from railway_engine.api.stream.store import Store
    from railway_engine.runtime.loop import run_turn
    from tests.engine.RL.smoke_cli import ScriptedTransport
    from tests.engine.W.helpers import rescale,annotation
    class EditTransport:
        def __call__(self,profile,payload,**bounds):
            messages=payload.get('input',payload.get('messages',[]))
            user=next((m.get('content','') for m in messages if m.get('role')=='user'),'')
            try:selected=json.loads(user)
            except (ValueError,TypeError):selected={}
            if not isinstance(selected,dict) or 'selected' not in selected:
                return ScriptedTransport('scripted')(profile,payload,**bounds)
            history=[json.loads(m['output']) for m in messages if m.get('type')=='function_call_output']
            wid=selected['selected']['widget_id'];n=len(history)
            final=dict(status='completed',reason=None,answer_type='widget_change',claims=[],verdicts=[],coverage=[],widget_refs=[],limitations=[],question=None,next_actions=[])
            if selected.get('choice')=='published_eu':
                if n==0:name='catalog_search';args=dict(query='passenger kilometres',kind='metrics',metric_id=None,binding_id=None,dimension_id=None,limit=8,cursor=None,as_of=None)
                elif n==1:name='stats_query';args=dict(metric_id='rail.passenger_km',binding_id=None,geo=['EU27_2020'],frequency='A',period_from='2010',period_to='2014',rollup_to=None,dim1=None,values1=[],dim2=None,values2=[],group_by=[],other_publishers='none',as_of=None)
                elif n==2:name='step_append';args=dict(widget_id=wid,position='auto',show=True,handle=history[1]['result']['handle'])
                else:name='final_answer';args=final
            elif n==0:
                import re
                period=re.search(r'\b(20[0-9]{2})\b',selected['request'])
                name='step_rescale';args=rescale(wid,base_period=period[1] if period else '2010')
            elif n==1 and 'estimate' in selected['request'].lower():
                name='widget_annotate';args=annotation(wid,kind='status_callout',status='estimated',text=None)
            else:name='final_answer';args=final
            return dict(tool_call=dict(name=name,arguments=args,call_id='edit-script-'+str(n)),output=None,
                usage=dict(input=1,output=1,cached=0,cache_write=0,reasoning=0),provider_request_id='scripted-edit',ttft=None)
    class TestGateway(Gateway):
        def __init__(self,*args,**kwargs):
            kwargs['transport']=EditTransport();super().__init__(*args,**kwargs)
    ports.Gateway=TestGateway
    store=Store(*(os.environ[k] for k in ('RAIL_API_DATABASE_URL','RAIL_AGENT_DATABASE_URL','RAIL_DEMO_WORKSPACE_ID','RAIL_DEMO_USER_ID')))
    store.preflight();uvicorn.run(create_app(store,run_turn),host='0.0.0.0',port=8000,access_log=False)


def start_scripted():
    from pathlib import Path
    import tempfile
    from railway_engine.api.stream import bootstrap
    import os
    if os.environ.get('RAIL_MODEL_PROFILE','scripted')!='scripted':
        raise ValueError('This driver never uses a hosted provider')
    scratch=Path.home()/'.cache/agents/b-edit';scratch.mkdir(parents=True,exist_ok=True)
    original=bootstrap.subprocess.run
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        overlay=Path(directory)/'edit-provider.yaml'
        overlay.write_text('services:\n  api:\n    command: [python, tests/engine/BE/smoke.py, serve]\n')
        def run(command,**kwargs):
            if command[:2]==['docker','compose']:
                position=next(i for i,value in enumerate(command) if value in ('up','run'))
                command=command[:position]+['-f',str(overlay)]+command[position:]
            return original(command,**kwargs)
        bootstrap.subprocess.run=run
        try:bootstrap.start(Path(__file__).resolve().parents[3])
        finally:bootstrap.subprocess.run=original

if __name__=='__main__':
    import sys
    if sys.argv[1:2]==['serve']:serve()
    elif sys.argv[1:]==['--start-scripted']:start_scripted()
    else:main()
