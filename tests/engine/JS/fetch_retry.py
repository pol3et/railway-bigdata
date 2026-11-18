"""Parsed-offer retry proof using synthetic compiler data and real scoped storage.

Run after fetch_browser against the assigned b-fetch Docker database. This uses
the real HTTP admission/action path with an injected executor; it does not prove
the production planner, browser transport, or numeric ingestion from the PDF.
"""
import argparse
import json
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

import psycopg
from fastapi.testclient import TestClient

from railway_engine.api.stream.ask_store import AskStore, Caller
from railway_engine.api.stream.http import create_app
from railway_engine.api.stream.store import Store
from railway_engine.ask.catalogue import ReferenceData
from railway_engine.ask.compile import compile_ask
from railway_engine.ask.execute import execute_pipeline
from railway_engine.models import gateway
from railway_engine.runtime.lifecycle import terminal
from tests.engine.AP import fixtures


def run(out):
    scope=json.loads((out/'system-scope.json').read_text())
    def url(role):return 'postgresql://'+role+'@127.0.0.1:55502/railway'
    os.environ['RAIL_FETCH_DATABASE_URL']=url('lane_fetch')
    os.environ['RAIL_JOB_BACKEND']='thin-ledger'
    store=Store(url('lane_api'),url('lane_agent'),scope['workspace_id'],scope['user_id'])
    parent=store.snapshot(scope['report_id'])
    status=store.fetch_by_offer(scope['offer']['offer_id'],scope['conversation_id'])
    assert status['state']=='parsed' and status['ask_again'] is not None
    action=status['ask_again']['action']
    assert action['stored_ask_ref']==scope['offer']['stored_ask_ref']
    assert action['patch_ref']==scope['offer']['patch_ref']
    calls=[];outputs=[];gateway_calls=[]
    def absent(*args,**kwargs):
        gateway_calls.append(True)
        raise AssertionError('The model gateway is absent in this fixture proof')
    gateway.Gateway=absent
    fresh=fixtures.snapshot()
    # Deliberately change fixture evidence after the parent was compiled. This
    # value is test data, never asserted as extracted from the fetched document.
    original=compile_ask(fixtures.ask(),fresh,question=fixtures.Q1,
        reference=ReferenceData(territories=fixtures.TERRITORIES))
    series=str(uuid5(NAMESPACE_URL,original.sources[0]['binding_id']+'AT'))
    changed=next(o for o in fresh['observations'] if o['series_id']==series and o['period_key']=='2014')
    old_value=changed['value_num'];changed['value_num']='777'
    assert old_value!='777'

    async def recording(workspace,conversation,request,*,context,cancel,deadline):
        assert request['message'] is None and request['action']==action
        caller=Caller(context,scope['report_id'],deadline,cancel)
        with psycopg.connect(url('lane_agent'),autocommit=True) as db:
            saved=AskStore(db).load(action['stored_ask_ref'],caller)
            patched=AskStore(db).apply_patch(action['stored_ask_ref'],action['patch_ref'],caller)
            assert patched==saved['ask'], 'Ask again must retain the exact saved intent'
            pipeline=compile_ask(patched,fresh,**saved['compile_context'],
                reference=ReferenceData(territories=fixtures.TERRITORIES))
            calls.append(pipeline.sha256)
            assert pipeline.snapshot_sha256!=saved['snapshot_sha256']
            with psycopg.connect(url('lane_evidence')) as executor:
                executor.execute('SET LOCAL ROLE rail_step_runner')
                result=execute_pipeline(pipeline,fresh,executor)
            row=next(r for r in result['sources'][0]['table'] if r['row_id']==changed['record_id'])
            assert row['values']['value']=='777' and result['citations']
            child=AskStore(db).publish(caller,scope['report_id'],pipeline,saved['compile_context'],[],
                parent_ref=action['stored_ask_ref'])
            assert AskStore(db).load(action['stored_ask_ref'],caller)==saved
            outputs.append(dict(parent=action['stored_ask_ref'],child=child,
                parent_snapshot=saved['snapshot_sha256'],fresh_snapshot=pipeline.snapshot_sha256,
                parent_unchanged=True,citations=len(result['citations']),
                old_fixture_value=old_value,fresh_fixture_value=row['values']['value']))
        yield terminal(context['agent_run_id'],'completed','fetch-retry-fixture')

    with psycopg.connect(url('rail_migrator'),autocommit=True) as audit:
        def ledger():return audit.execute('SELECT count(*) FROM ops.model_call WHERE workspace_id=%s',
            (scope['workspace_id'],)).fetchone()[0]
        before=ledger()
        click=dict(conversation_id=scope['conversation_id'],report_id=scope['report_id'],client_request_id=str(uuid4()),
            message=None,selection=[],answer_to=None,action=action)
        with TestClient(create_app(store,recording,origin='http://testserver')) as client:
            response=client.post('/api/chat',json=click,headers={'origin':'http://testserver'})
            assert response.status_code==200 and 'fetch-retry-fixture' in response.text,response.text
            replay=client.post('/api/chat',json=click,headers={'origin':'http://testserver'})
            assert replay.text==response.text and len(calls)==1
            reopened=client.get('/api/reports/'+scope['report_id']).json()
        retained=[p for p in reopened['parts'] if p['run_id']==scope['origin_run_id']]
        expected=[p for p in parent['parts'] if p['run_id']==scope['origin_run_id']]
        assert retained==expected
        assert before==ledger()==0 and gateway_calls==[]
        value=dict(proof='synthetic compiler/executor after real PDF fetch; in-process HTTP client',
            status='PASS',production_planner_proven=False,browser_retry_transport_proven=False,
            action=action,outputs=outputs,compiler_calls=len(calls),replay_same_stream=True,
            parent_parts_unchanged=True,model_ledger_before=before,model_ledger_after=ledger(),
            gateway_constructions=len(gateway_calls),live_calls=0,spend_micro_usd=0)
        (out/'system-retry-fixture.json').write_text(json.dumps(value,indent=2)+'\n')
        (out/'system-retry-events.txt').write_text(response.text)
    print('PASS: parsed offer -> exact empty Ask patch -> fresh fixture compile/execute -> saved child; replay compiles once; parent unchanged; gateway absent and ledger delta zero. Production planner remains unproven.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence',type=Path,required=True)
    run(parser.parse_args().evidence.resolve())
