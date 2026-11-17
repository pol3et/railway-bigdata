"""S1: real storage and HTTP, with an injected fixture compiler/executor.

This is a storage foundation proof, not a claim about the future production
planner. The model gateway is deliberately unavailable throughout the journey.
"""
import argparse
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4, uuid5, NAMESPACE_URL

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))


def run(out):
    import psycopg
    from fastapi.testclient import TestClient
    from railway_engine.api.stream.ask_store import AskStore,Caller
    from railway_engine.api.stream.http import create_app
    from railway_engine.api.stream.store import Store
    from railway_engine.ask.compile import compile_ask,apply_patch
    from railway_engine.ask.catalogue import ReferenceData
    from railway_engine.ask.execute import execute_pipeline
    from railway_engine.runtime.lifecycle import terminal
    from railway_engine.models import gateway

    spec=importlib.util.spec_from_file_location('ask_fixtures',ROOT/'tests/engine/AP/fixtures.py')
    f=importlib.util.module_from_spec(spec);spec.loader.exec_module(f)
    url=os.environ['RAIL_ASK_PROOF_DATABASE']
    def write(name,data): (out/name).write_text(json.dumps(data,indent=2,default=str)+'\n')
    gateway_calls=[];compiler_calls=[]
    def absent(*args,**kwargs):
        gateway_calls.append(True)
        raise RuntimeError('Model gateway intentionally absent')
    gateway.Gateway=absent
    with psycopg.connect(url,autocommit=True) as db:
        scope=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
                   user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
        store=Store(url,url,**scope)
        boot=store.bootstrap(dict(client_request_id=str(uuid4()),title='Stored Ask system proof'))
        request=dict(**boot,client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text=f.Q1),selection=[],answer_to=None)
        origin=store.admit(request)
        who=Caller(origin['context'],boot['report_id'],time.monotonic()+45)
        snap=f.snapshot();reference=ReferenceData(territories=f.TERRITORIES)
        compiled=compile_ask(f.ask(),snap,question=f.Q1,reference=reference)
        patch=dict(steps=[{'op':'change.pct','from':'2010','to':'2014','by':'geo'}])
        alternative=compile_ask(apply_patch(compiled.ask,patch),snap,question=f.Q1,reference=reference)
        offer=dict(patch_id=str(uuid4()),kind='suggestion',label='Compare 2010 to 2014 instead',patch_format='ask-field-merge/1',patch=patch,
                   validation='compiled',proof=[dict(patch=patch,pipeline_sha256=alternative.sha256,snapshot_sha256=alternative.snapshot_sha256,observed_cells=alternative.coverage['observed'])])
        context=dict(question=f.Q1,trusted_context={})
        with db.transaction():
            db.execute('SET LOCAL ROLE rail_agent_writer')
            ref=AskStore(db).publish(who,boot['report_id'],compiled,context,[offer])
            action=dict(kind='ask_patch',stored_ask_ref=ref,patch_ref=offer['patch_id'])
            store_event=dict(seq=1,part_id='sg:'+origin['run_id'],type='data-suggestions',data=dict(kind='ask_patch',items=[dict(id='earlier',label=offer['label'],consequence='Uses the earlier endpoint',action=action)]))
            AskStore(db).sql('stream_append',origin['context'],store_event,None)
        store.finish(origin['context'],terminal(origin['run_id'],'completed','fixture-answer'))
        before=AskStore(db).load(ref,who)
        reopened=Store(url,url,**scope).snapshot(boot['report_id'])
        assert any(p['part']['type']=='data-suggestions' for p in reopened['parts'])
        # Refresh a held value after publication. The injected compiler must
        # freeze this snapshot at the click, never reuse the parent's snapshot.
        fresh=deepcopy(snap)
        series_id=str(uuid5(NAMESPACE_URL,compiled.sources[0]['binding_id']+'AT'))
        changed=next(o for o in fresh['observations'] if o['series_id']==series_id and o['period_key']=='2014')
        old_value=changed['value_num']
        assert old_value!='777'
        changed['value_num']='777'
        ledger_before=db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]
        outputs=[]
        async def recording(ws,cv,req,*,context,cancel,deadline):
            current=Caller(context,boot['report_id'],deadline,cancel)
            with psycopg.connect(url,autocommit=True) as worker:
                patched=AskStore(worker).apply_patch(req['action']['stored_ask_ref'],req['action']['patch_ref'],current)
                saved=AskStore(worker).load(ref,current)
                p=compile_ask(patched,fresh,question=saved['compile_context']['question'],trusted_context=saved['compile_context']['trusted_context'],reference=reference)
                compiler_calls.append(p.sha256)
                with worker.transaction():
                    worker.execute('SET LOCAL ROLE rail_step_runner')
                    result=execute_pipeline(p,fresh,worker)
                refreshed=next(row for row in result['sources'][0]['table'] if row['row_id']==changed['record_id'])
                assert refreshed['values']['value']=='777'
                child=AskStore(worker).publish(current,boot['report_id'],p,saved['compile_context'],[],parent_ref=ref)
                outputs.append(dict(ref=child,snapshot=p.snapshot_sha256,pipeline=p.sha256,status=result['status'],citations=len(result['citations']),old_fixture_value=old_value,fresh_fixture_value=refreshed['values']['value']))
            yield terminal(context['agent_run_id'],'completed','fixture-compiled')
        click=dict(**boot,client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=action)
        with TestClient(create_app(store,recording,origin='http://testserver')) as client:
            response=client.post('/api/chat',json=click,headers={'origin':'http://testserver'})
            assert response.status_code==200 and 'fixture-compiled' in response.text,response.text
            replay=client.post('/api/chat',json=click,headers={'origin':'http://testserver'})
            assert replay.text==response.text and len(compiler_calls)==1
            readback=client.get('/api/reports/'+boot['report_id']).json()
        assert outputs[0]['snapshot']!=compiled.snapshot_sha256 and outputs[0]['citations']>0
        assert gateway_calls==[]
        ledger_after=db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]
        assert ledger_before==ledger_after
        after=AskStore(db).load(ref,who)
        assert before==after
        cancelled=store.admit(click | {'client_request_id':str(uuid4())})
        store.cancel(cancelled['run_id'])
        assert store.admit(click | {'client_request_id':cancelled['request']['client_request_id']})['replayed']
        assert not store.read(cancelled['run_id'])['active']
        assert Store(url,url,**scope).snapshot(boot['report_id'])['parts']
        write('system.json',dict(proof='synthetic storage foundation with injected compiler/executor',status='PASS',outputs=outputs,compiler_calls=len(compiler_calls),gateway_constructions=len(gateway_calls),cancelled=cancelled['run_id']))
        write('before-after.json',dict(before=before,after=after,unchanged=True))
        write('replay.json',dict(same_stream=replay.text==response.text,reopened=readback['conversation_id'],run=response.headers['x-run-id']))
        write('ledger-delta.json',dict(before=ledger_before,after=ledger_after,delta=ledger_after-ledger_before,live_calls=0,spend_micro_usd=0))
        events=store.read(response.headers['x-run-id'])['events']
        (out/'events.jsonl').write_text(''.join(json.dumps(e,default=str)+'\n' for e in events))
    print('D3/S1 PASS: HTTP chip -> authorized Ask -> fresh fixture compile/execute -> durable child -> replay; parent unchanged; cancelled and reopened; gateway constructions=0, ledger delta=0')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inside',action='store_true');parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    if args.inside:run(args.out)
    else:
        from ask_smoke import stack,model_absent
        with stack(args.out.resolve()) as (compose,env):model_absent(args.out,compose,env)


if __name__=='__main__':main()
