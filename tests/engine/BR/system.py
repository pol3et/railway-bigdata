"""CLI process-kill/restart proof using the full stack and only a scripted wire."""
import argparse
import asyncio
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from uuid import uuid4

QUESTION='Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014; show both series and each country change.'
OUT=Path('/rail/data/system')
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))


def cli(fault,argv):
    from railway_engine.models import Gateway
    from railway_engine.runtime.loop import ports,service
    from railway_engine.runtime.loop import cli as cli_module
    main=cli_module.main
    original_ask=cli_module.ask
    async def diagnosed(*args,**kwargs):
        try:return await original_ask(*args,**kwargs)
        except Exception as exc:
            import traceback
            print(json.dumps({'host_error':type(exc).__name__,'sqlstate':getattr(exc,'sqlstate',None),'frames':[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)]}),file=sys.stderr)
            raise
    cli_module.ask=diagnosed
    from tests.engine.RL.smoke_cli import ScriptedTransport
    class RecordedGateway(Gateway):
        def __init__(self,*args,**kwargs):
            wire=ScriptedTransport('scripted')
            def remote(*values,**bounds):
                with (OUT/'provider-calls.jsonl').open('a') as log:
                    log.write(json.dumps({'at':time.monotonic(),'pid':os.getpid()})+'\n')
                return wire(*values,**bounds)
            kwargs['transport']=remote
            super().__init__(*args,**kwargs)
    ports.Gateway=RecordedGateway
    if fault=='settlement':
        from railway_engine.models import bounded_io
        bounded_io._worker=blocked_settlement_worker
    original=service.run_turn
    async def interrupted(*args,**kwargs):
        if fault=='admission':
            await asyncio.sleep(60)
        async for event in original(*args,**kwargs):
            if fault=='widget' and event['type']=='data-widget':
                await asyncio.sleep(60)
            yield event
    service.run_turn=interrupted
    return main(argv)


def admin():
    import psycopg
    return psycopg.connect(os.environ['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True)


def store():
    from railway_engine.api.stream.store import Store
    return Store(os.environ['RAIL_API_DATABASE_URL'],os.environ['RAIL_AGENT_DATABASE_URL'],
                 os.environ['RAIL_DEMO_WORKSPACE_ID'],os.environ['RAIL_DEMO_USER_ID'])


def calls():
    path=OUT/'provider-calls.jsonl'
    return len(path.read_text().splitlines()) if path.exists() else 0


def question(conversation,request,output,*,fault='none'):
    output.unlink(missing_ok=True)
    args=[sys.executable,__file__,'--cli','--fault',fault,'ask','--workspace-id',os.environ['RAIL_DEMO_WORKSPACE_ID'],
          '--user-id',os.environ['RAIL_DEMO_USER_ID'],'--conversation-id',conversation,
          '--client-request-id',request,'--question',QUESTION,'--output',str(output)]
    log=output.with_suffix('.log').open('w')
    return subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT),log


def ask(conversation,request,output,*,expected_code=0):
    proc,log=question(conversation,request,output)
    try:
        assert proc.wait(timeout=50)==expected_code,output.with_suffix('.log').read_text()
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
        log.close()
    return json.loads(output.read_text())


def normal(path):
    conversation=store().bootstrap(dict(client_request_id=str(uuid4()),title='BR normal replay'))['conversation_id']
    request=str(uuid4());before=calls()
    first=ask(conversation,request,path/'first.json');after=calls()
    assert first['events'][-1]['data']['status']=='completed'
    assert any(e['type']=='data-widget' for e in first['events'])
    second=ask(conversation,request,path/'replay.json')
    assert second['replayed'] and first['events']==second['events'] and calls()==after and after>before
    with admin() as db:
        assert db.execute("SELECT count(*) FROM conv.stream_event WHERE run_id=%s AND event->>'type'='data-run'",(first['run_id'],)).fetchone()==(1,)
    return dict(normal=True,replay=True,new_calls=after-before,run_id=first['run_id'])


def killed(path,online):
    outputs=[]
    for fault in ('admission','widget'):
        conversation=store().bootstrap(dict(client_request_id=str(uuid4()),title='BR kill '+fault))['conversation_id']
        request=str(uuid4());output=path/(fault+'.json')
        proc,log=question(conversation,request,output,fault=fault)
        run=None
        try:
            until=time.monotonic()+40
            with admin() as db:
                while time.monotonic()<until:
                    assert proc.poll() is None,'CLI exited before kill point'
                    row=db.execute('SELECT id FROM conv.agent_run WHERE conversation_id=%s AND client_request_id=%s',(conversation,request)).fetchone()
                    if row:
                        run=str(row[0])
                        if fault=='admission' or db.execute('SELECT count(*) FROM serve.widget_version WHERE agent_run_id=%s',(run,)).fetchone()[0]:break
                    time.sleep(.05)
                else:raise AssertionError('Kill barrier not reached')
            proc.kill();proc.wait(timeout=5)
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
            log.close()
        before=calls()
        # Real heartbeat lease, without editing database time to manufacture expiry.
        time.sleep(16)
        if online:
            until=time.monotonic()+5
            while store().read(run)['active'] and time.monotonic()<until:time.sleep(.1)
            assert not store().read(run)['active'],'API sweep did not close dead CLI'
        else:
            assert store().read(run)['active'],'No API is running in this case'
        recovered=ask(conversation,request,path/(fault+'-replay.json'),expected_code=1 if fault=='admission' else 0)
        assert recovered['replayed'] and calls()==before
        terminal=recovered['events'][-1]['data']
        assert terminal['status']==('partial' if fault=='widget' else 'failed')
        with admin() as db:
            versions=db.execute('SELECT widget_id,version FROM serve.widget_version WHERE agent_run_id=%s',(run,)).fetchall()
            assert db.execute("SELECT count(*) FROM conv.stream_event WHERE run_id=%s AND event->>'type'='data-run'",(run,)).fetchone()==(1,)
        refs=[(e['data']['widget_id'],e['data']['version']) for e in recovered['events'] if e['type']=='data-widget']
        assert refs==[(str(w),v) for w,v in versions]
        outputs.append(dict(run_id=run,fault=fault,recovered=True,provider_calls_unchanged=True,versions=refs))
    return {'kills':outputs}


def blocked_settlement_worker(channel,death,deadline):
    from railway_engine.models.bounded_io import _worker
    from railway_engine.models.ledger import PostgresLedger
    def stall(*args,**kwargs):time.sleep(60)
    PostgresLedger.finish=stall
    _worker(channel,death,deadline)


def blocked(path):
    import psycopg
    # Every object except provider wire uses the production implementation.
    from railway_engine.models import Gateway,PostgresLedger,Profile,load_settings,bounded_io
    from railway_engine.runtime.loop.host import ModelStorage
    from railway_engine.api.stream.http import terminal
    from railway_engine.models.cli import main
    s=store();boot=s.bootstrap(dict(client_request_id=str(uuid4()),title='BR settlement timeout'))
    req=dict(conversation_id=boot['conversation_id'],report_id=boot['report_id'],client_request_id=str(uuid4()),
             message=dict(id=str(uuid4()),text=QUESTION),selection=[],answer_to=None)
    admission=s.admit(req)
    with psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True) as db:
        profile=Profile('hosted','scripted-test','scripted-test','scripted-test',capabilities=dict(tool_calling=True,named_tool_choice=True,concurrency=1,input_token_upper_bound=262144))
        def transport(*args,**kwargs):
            return dict(output='Synthetic settlement evidence',usage=dict(input=1,cached=0,cache_write=0,output=1,reasoning=0),provider_request_id='br-settlement-receipt')
        gateway=Gateway(PostgresLedger(os.environ['RAIL_API_DATABASE_URL']),ModelStorage(os.environ['RAIL_RAW_ROOT'],db),
                        load_settings(),profile,workspace_id=s.scope['workspace_id'],source_id=os.environ['RAIL_MODEL_SOURCE_ID'],transport=transport)
        original=bounded_io._worker;bounded_io._worker=blocked_settlement_worker
        start=time.monotonic();deadline=start+3
        try:
            try:
                gateway.complete('analyst',[],None,None,None,dict(kind='agent',agent_run_id=admission['run_id'],step='timeout'),'interactive',deadline=deadline)
            except TimeoutError as exc:attempt=exc.unresolved_attempt_id
            else:raise AssertionError('Expected bounded settlement timeout')
        finally:bounded_io._worker=original
        elapsed=time.monotonic()-start
        assert elapsed<=3.25
    time.sleep(max(0,deadline-time.monotonic())+.05)
    with admin() as db:
        row=db.execute('SELECT receipt_sha,receipt FROM admin.v_model_reconciliation WHERE attempt_id=%s',(attempt,)).fetchone()
        assert row and row[0]
    decision=path/'decision.json';decision.write_text(json.dumps(dict(action='settle',reason='Verified scripted response receipt',receipt_sha=row[0],result=row[1])))
    command=['reconcile','--workspace-id',s.scope['workspace_id'],'--attempt-id',attempt,'--operator-id',s.scope['user_id'],'--request-id',str(uuid4()),'--decision',str(decision)]
    assert main(command)==0 and main(command)==0
    with admin() as db:
        assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE model_call_id=%s AND kind='release'",(attempt,)).fetchone()==(1,)
    # This second attempt returns provider evidence only after the runtime fence.
    from datetime import timedelta
    from psycopg.types.json import Jsonb
    expires=datetime.now(UTC)+timedelta(seconds=.4)
    late_request=dict(workspace_id=s.scope['workspace_id'],role='analyst',profile='hosted',provider='scripted-test',
        model_id='scripted-test',prompt_version='test',input_digest=uuid4().hex*2,prefix_hash=None,
        role_setting_version='2026-11-15.1',capability_record_sha=None,
        run_ref=dict(kind='agent',agent_run_id=admission['run_id'],step='late-receipt'),priority='interactive',
        input_bound=1,max_output_tokens=1,deadline_at=expires.isoformat())
    ledger=PostgresLedger(os.environ['RAIL_API_DATABASE_URL'])
    late=ledger.reserve(late_request)['attempt_id']
    time.sleep(max(0,(expires-datetime.now(UTC)).total_seconds())+.05)
    late_result=dict(status='ok',usage=dict(input=1,cached=0,cache_write=0,output=1,reasoning=0),
        latency_ms=500,ttft_ms=None,provider_request_id='br-late-receipt-'+str(uuid4()),response_artifact_sha=None)
    with psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True) as db:
        try:db.execute('SELECT ops.stage_model_completion(%s,%s,%s)',(late,Jsonb(late_result),expires))
        except psycopg.errors.ObjectNotInPrerequisiteState:pass
        else:raise AssertionError('Runtime staged receipt after deadline')
    import hashlib
    evidence=json.dumps(late_result,sort_keys=True).encode()
    (path/'late-provider-evidence.json').write_bytes(evidence)
    receipt_file=path/'late-receipt.json'
    receipt_file.write_text(json.dumps(dict(provider='scripted-test',evidence_sha=hashlib.sha256(evidence).hexdigest(),
        reason='Verified synthetic provider receipt received after expiry',result=late_result)))
    command=['receipt','--workspace-id',s.scope['workspace_id'],'--attempt-id',late,'--operator-id',s.scope['user_id'],
        '--request-id',str(uuid4()),'--receipt',str(receipt_file)]
    assert main(command)==0 and main(command)==0
    with admin() as db:
        receipt_sha,state=db.execute('SELECT receipt_sha,state FROM admin.v_model_reconciliation WHERE attempt_id=%s',(late,)).fetchone()
        assert state=='unresolved' and receipt_sha
        assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE model_call_id=%s AND kind='release'",(late,)).fetchone()==(0,)
    late_decision=path/'late-decision.json'
    late_decision.write_text(json.dumps(dict(action='settle',reason='Matched verified late evidence',receipt_sha=receipt_sha,result=late_result)))
    command=['reconcile','--workspace-id',s.scope['workspace_id'],'--attempt-id',late,'--operator-id',s.scope['user_id'],
        '--request-id',str(uuid4()),'--decision',str(late_decision)]
    assert main(command)==0 and main(command)==0
    with admin() as db:
        assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE model_call_id=%s AND kind='release'",(late,)).fetchone()==(1,)
    s.finish(admission['context'],terminal(admission['run_id'],'failed','TIMEOUT'))
    next_run=ask(boot['conversation_id'],str(uuid4()),path/'after-timeout.json')
    assert next_run['events'][-1]['data']['status']=='completed'
    return dict(settlement_bounded=True,elapsed_seconds=elapsed,attempt_id=attempt,one_release=True,subsequent_question=True,late_receipt_intake=True,late_runtime_stage_denied=True)


def signals(path):
    results=[]
    for sig in (signal.SIGINT,signal.SIGTERM):
        conversation=store().bootstrap(dict(client_request_id=str(uuid4()),title='BR signal cancellation'))['conversation_id']
        request=str(uuid4());output=path/(sig.name+'.json')
        proc,log=question(conversation,request,output,fault='settlement')
        try:
            until=time.monotonic()+40
            with admin() as db:
                while time.monotonic()<until:
                    assert proc.poll() is None,'CLI exited before settlement barrier'
                    count=db.execute("""SELECT count(*) FROM ops.admin_action receipt JOIN ops.admin_action started
                      ON receipt.target_id=started.request_id::text AND started.action='model_attempt_started'
                      JOIN conv.agent_run run ON run.id=(started.params->'run_ref'->>'agent_run_id')::uuid
                      WHERE receipt.action='model_completion_staged' AND run.client_request_id=%s""",(request,)).fetchone()[0]
                    if count:break
                    time.sleep(.05)
                else:raise AssertionError('Settlement signal barrier not reached')
            before=calls();start=time.monotonic();proc.send_signal(sig)
            assert proc.wait(timeout=5)==0,output.with_suffix('.log').read_text()
            elapsed=time.monotonic()-start
            saved=json.loads(output.read_text())
            assert saved['events'][-1]['data']['status']=='cancelled' and calls()==before
            assert elapsed<5
            results.append(dict(signal=sig.name,cancelled=True,seconds=elapsed,no_further_calls=True))
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
            log.close()
    return results


def permissions(path):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta
    import psycopg
    from psycopg.types.json import Jsonb
    from railway_engine.models import PostgresLedger
    from railway_engine.db.serving import ServingStore
    s=store();boot=s.bootstrap(dict(client_request_id=str(uuid4()),title='BR permission races'))
    request=dict(conversation_id=boot['conversation_id'],report_id=boot['report_id'],client_request_id=str(uuid4()),
                 message=dict(id=str(uuid4()),text=QUESTION),selection=[],answer_to=None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        admissions=list(pool.map(lambda _:s.admit(request),range(2)))
    assert admissions[0]['run_id']==admissions[1]['run_id']
    assert sum(not a['replayed'] for a in admissions)==1
    a=admissions[0];ledger=PostgresLedger(os.environ['RAIL_API_DATABASE_URL'])
    expires=datetime.now(UTC)+timedelta(seconds=1)
    req=dict(workspace_id=s.scope['workspace_id'],role='analyst',profile='hosted',provider='scripted-test',
             model_id='scripted-test',prompt_version='test',input_digest=uuid4().hex*2,prefix_hash=None,
             role_setting_version='2026-11-15.1',capability_record_sha=None,
             run_ref=dict(kind='agent',agent_run_id=a['run_id'],step='operator-race'),priority='interactive',
             input_bound=1,max_output_tokens=1,deadline_at=expires.isoformat())
    attempt=ledger.reserve(req)['attempt_id']
    completion=dict(status='ok',usage=dict(input=1,cached=0,cache_write=0,output=1,reasoning=0),
                    latency_ms=1,ttft_ms=None,provider_request_id='br-operator-race',response_artifact_sha=None)
    receipt=ledger.stage(attempt,completion,expires.isoformat())
    decision=dict(action='settle',reason='Verified synthetic race receipt',receipt_sha=receipt['receipt_sha'],result=completion)
    command=(s.scope['workspace_id'],attempt,s.scope['user_id'],str(uuid4()),Jsonb(decision))
    with psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True) as db:
        try:db.execute('SELECT ops.reconcile_model_call(%s,%s,%s,%s,%s)',command)
        except psycopg.errors.InsufficientPrivilege:pass
        else:raise AssertionError('Runtime role reconciled money')
    time.sleep(max(0,(expires-datetime.now(UTC)).total_seconds())+.05)
    def reconcile(_):
        with psycopg.connect(os.environ['RAIL_ADMIN_OPS_DATABASE_URL'],autocommit=True) as db:
            return db.execute('SELECT ops.reconcile_model_call(%s,%s,%s,%s,%s)',command).fetchone()[0]
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(reconcile,range(2)))
    assert results[0]==results[1] and results[0]['state']=='settled'
    with admin() as db:
        foreign=str(db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0])
        assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE model_call_id=%s AND kind='release'",(attempt,)).fetchone()==(1,)
    with psycopg.connect(os.environ['RAIL_ADMIN_OPS_DATABASE_URL'],autocommit=True) as db:
        try:db.execute('SELECT ops.reconcile_model_call(%s,%s,%s,%s,%s)',(foreign,*command[1:]))
        except psycopg.errors.InsufficientPrivilege:pass
        else:raise AssertionError('Foreign workspace accepted')
    with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(lambda _:s.cancel(a['run_id']),range(2)))
    assert len(s.read(a['run_id'])['events'])==1
    with psycopg.connect(os.environ['RAIL_EVIDENCE_DATABASE_URL'],autocommit=True) as db:
        try:
            ServingStore(db).save_result(a['context'] | {'idempotency_key':str(uuid4())},
                dict(kind='stats_query',normalised_args={},source_time_basis='captured',engine_version='test',
                     status='success',row_count=0,output=[],render_tables={}),[])
        except psycopg.errors.ObjectNotInPrerequisiteState:pass
        else:raise AssertionError('Stale producer committed a result')
    return dict(one_admission=True,one_operator_release=True,one_terminal=True,wrong_role_denied=True,foreign_scope_denied=True,late_commit_denied=True,signals=signals(path))


def inside(case):
    OUT.mkdir(parents=True,exist_ok=True)
    path=OUT/case;path.mkdir(exist_ok=True)
    start=time.monotonic()
    if case=='normal-replay':checks=normal(path)
    elif case in ('kill-online','kill-offline'):checks=killed(path,case=='kill-online')
    elif case=='blocked-finalization':checks=blocked(path)
    elif case=='permissions-races':checks=permissions(path)
    else:raise ValueError('Unknown case')
    with admin() as db:
        queries={'run-states':"SELECT coalesce(jsonb_agg(to_jsonb(x)),'[]') FROM (SELECT id,status,terminal_reason FROM conv.agent_run) x",
                 'ledger':"SELECT coalesce(jsonb_agg(to_jsonb(x)),'[]') FROM admin.v_model_reconciliation x",
                 'events':"SELECT coalesce(jsonb_agg(to_jsonb(x)),'[]') FROM (SELECT run_id,seq,event FROM conv.stream_event ORDER BY run_id,seq) x"}
        for name,query in queries.items():
            records=db.execute(query).fetchone()[0]
            (path/(name+('.jsonl' if name=='events' else '.json'))).write_text(''.join(json.dumps(r)+'\n' for r in records) if name=='events' else json.dumps(records,indent=2))
    (path/'timings.json').write_text(json.dumps(dict(total_seconds=time.monotonic()-start)))
    (path/'assertions.json').write_text(json.dumps(checks,indent=2))
    (path/'summary.md').write_text(case+': all executed assertions passed; scripted provider only.\n')
    print(json.dumps({'case':case,'assertions':checks}),flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--inside');parser.add_argument('--cli',action='store_true');parser.add_argument('--fault',default='none')
    parser.add_argument('--project',default='b-run-residual');parser.add_argument('--port',type=int,default=55478);parser.add_argument('--out',type=Path)
    args,rest=parser.parse_known_args()
    if args.cli:return cli(args.fault,rest)
    if args.inside:inside(args.inside);return 0
    from tests.engine.BR.smoke import Stack,DATA,ATTEMPT
    stack=Stack(args.project,args.port)
    try:
        stack.start()
        for case in ['normal-replay','kill-online']:stack.inside(case)
        stack.compose('stop','api')
        stack.inside('kill-offline')
        stack.compose('up','-d','--no-build','--no-deps','--wait','api')
        for case in ['blocked-finalization','permissions-races']:stack.inside(case)
    finally:stack.close()
    import shutil
    target=args.out or ATTEMPT/'system';target.mkdir(parents=True,exist_ok=True)
    cases=['normal-replay','kill-online','kill-offline','blocked-finalization','permissions-races']
    for case in cases:shutil.copytree(DATA/'system'/case,target/case,dirs_exist_ok=True)
    for name in ('events.jsonl','run-states.json','ledger.json'):
        shutil.copyfile(DATA/'system/permissions-races'/name,target/name)
    assertions={case:json.loads((target/case/'assertions.json').read_text()) for case in cases}
    timings={case:json.loads((target/case/'timings.json').read_text()) for case in cases}
    (target/'assertions.json').write_text(json.dumps(assertions,indent=2))
    (target/'timings.json').write_text(json.dumps(timings,indent=2))
    (target/'summary.md').write_text('All system assertions passed: comparison/replay; SIGKILL and exact-version recovery without generation; bounded settlement; duplicate operator decision, one release; subsequent question; API-offline recovery; permission races; SIGINT/SIGTERM cancellation. Scripted provider only.\n')
    return 0


if __name__=='__main__':raise SystemExit(main())
