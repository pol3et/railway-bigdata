"""U19/U20/U22/U24: frozen suites, durable schedules, fresh identities and replay."""
import asyncio
from copy import deepcopy
from uuid import uuid4
import pytest
from railway_engine.evaluation.checkpoint.runner import run_suite, Journal, recover, replay
from railway_engine.review import digest

def suite(truth):
    corpus={'entries':[]};state={'history':[],'widgets':[],'reset_recipe':'fresh-conversation'}
    truth=deepcopy(truth);truth.update(corpus_sha256=digest(corpus),start_state_sha256=digest(state))
    return dict(experiment_id='synthetic-run',cases=[truth],corpus=corpus,start_state=state,
        arms=[dict(id='engine',config={'live':False},model='synthetic')],repeats=2)

class Host(Journal):
    """EH-only unit host; production uses EngineStore and the real run_turn port."""
    async def begin(self,row,question,state):
        ctx=dict(workspace_id=str(uuid4()),conversation_id=str(uuid4()),agent_run_id=row['run_id'])
        return ctx,dict(message={'text':question})
    async def finish(self,context,row,events):return dict(effects=[],attempt_ids=[str(uuid4())],fresh=True,reused=False)
    def expose(self,*args):pass

async def port(workspace_id,conversation_id,user_message,*,context,cancel,deadline):
    assert 'targets' not in str(user_message)+str(context)
    yield dict(seq=1,type='data-run',part_id='r:'+context['agent_run_id'],data=dict(status='refused',finish_reason='NO_EVIDENCE',widget_ids=[],latency_ms=1,first_widget_ms=None,spend_micros=0,budget='settled'))

def test_fresh_identities_and_schedule(truth,tmp_path):
    host=Host(tmp_path)
    result=asyncio.run(run_suite(suite(truth),runtime=port,store=host,deadline_s=1))
    assert len(result['outcomes'])==2
    assert len({r['run_id'] for r in result['outcomes']})==2
    assert len({r['request_id'] for r in result['outcomes']})==2
    assert len({r['attempt_ids'][0] for r in result['outcomes']})==2
    assert (host.directory/'schedule.json').is_file()

def test_protocol_failure_records_safe_stack_locations(truth,tmp_path):
    import json
    async def malformed(*args,**kwargs):
        async for event in port(*args,**kwargs):
            event['seq']=0
            yield event
    host=Host(tmp_path)
    result=asyncio.run(run_suite(suite(truth),runtime=malformed,store=host,deadline_s=1))
    assert all(row['outcome']=='failed' for row in result['outcomes'])
    records=[json.loads(line) for line in (host.directory/'errors.jsonl').read_text().splitlines()]
    assert len(records)==2 and all(r['type']=='ValueError' for r in records)
    assert all('/' not in frame['file'] for r in records for frame in r['frames'])

def test_runtime_sequences_may_have_gaps_but_must_increase(truth,tmp_path):
    async def gaps(*args,**kwargs):
        yield dict(seq=1,type='data-progress',part_id='op:test',data=dict(
            operation_id=kwargs['context']['agent_run_id'],tool_call_id=None,slot_id=None,
            stage='evidence',status='running',label='Checking evidence',elapsed_ms=1,
            completed=None,total=None,placement=None))
        async for event in port(*args,**kwargs):
            event['seq']=3
            yield event
    result=asyncio.run(run_suite(suite(truth),runtime=gaps,store=Host(tmp_path),deadline_s=1))
    assert all(row['outcome']=='completed' for row in result['outcomes'])

def test_selection_and_execution_are_both_audited(truth,tmp_path):
    exposed=[]
    class Audited(Host):
        def expose(self,case,kind,ref,row):exposed.append((kind,ref))
    result=asyncio.run(run_suite(suite(truth),runtime=port,store=Audited(tmp_path),deadline_s=1))
    for row in result['outcomes']:
        assert ('selection',row['run_id']) in exposed
        assert ('evaluation_run',row['run_id']) in exposed

def test_timeout_closes_iterator_and_retains_cases(truth,tmp_path):
    closed=[]
    async def slow(*args,**kwargs):
        try:
            await asyncio.sleep(1)
            yield {}
        finally:closed.append(True)
    result=asyncio.run(run_suite(suite(truth),runtime=slow,store=Host(tmp_path),deadline_s=.02))
    assert [r['outcome'] for r in result['outcomes']]==['timed_out','timed_out']
    assert len(closed)==2

def test_preparation_does_not_consume_the_runtime_allowance(truth,tmp_path):
    import time
    class Prepared(Host):
        async def begin(self,*args):
            await asyncio.sleep(.06)
            return await super().begin(*args)
    remaining=[]
    async def measured(*args,**kwargs):
        remaining.append(kwargs['deadline']-time.monotonic())
        async for event in port(*args,**kwargs):yield event
    result=asyncio.run(run_suite(suite(truth),runtime=measured,store=Prepared(tmp_path),deadline_s=.1))
    assert all(r['outcome']=='completed' for r in result['outcomes'])
    assert all(value>.08 for value in remaining)
    assert all(r['preparation_ms']>=50 for r in result['outcomes'])
    assert all(r['latency_ms']>=r['preparation_ms'] for r in result['outcomes'])

@pytest.mark.parametrize('blocking',[False,True])
def test_overdue_preparation_never_dispatches(truth,tmp_path,blocking):
    import time
    class Overdue(Host):
        async def begin(self,*args):
            if blocking:time.sleep(.03)
            else:await asyncio.sleep(.03)
            return await super().begin(*args)
    dispatched=[]
    async def forbidden(*args,**kwargs):
        dispatched.append(True)
        async for event in port(*args,**kwargs):yield event
    result=asyncio.run(run_suite(suite(truth),runtime=forbidden,store=Overdue(tmp_path),deadline_s=.01))
    assert not dispatched
    assert all(r['outcome']=='timed_out' for r in result['outcomes'])

def test_cached_attempt_rejected(truth,tmp_path):
    class Cached(Host):
        async def finish(self,*args):return dict(effects=[],attempt_ids=['00000000-0000-4000-8000-000000000001'],fresh=False,reused=True)
    result=asyncio.run(run_suite(suite(truth),runtime=port,store=Cached(tmp_path),deadline_s=1))
    assert all(r['outcome']=='failed' for r in result['outcomes'])

def test_widget_category_reaches_runtime(truth,tmp_path):
    s=suite(truth);s['cases'][0]['category']='widget_operation'
    result=asyncio.run(run_suite(s,runtime=port,store=Host(tmp_path),deadline_s=1))
    assert len(result['outcomes'])==2 and all(r['outcome']=='completed' for r in result['outcomes'])

@pytest.mark.parametrize('reason,want',[('approval_required','completed'),('EDIT_FAILED','failed')])
def test_waiting_for_approval_finishes_as_a_proposal_not_a_mutation(truth,tmp_path,reason,want):
    async def proposing(*args,**kwargs):
        async for event in port(*args,**kwargs):
            event['data'].update(status='awaiting_approval',finish_reason=reason)
            yield event
    s=suite(truth);s['cases'][0]['category']='widget_operation'
    result=asyncio.run(run_suite(s,runtime=proposing,store=Host(tmp_path),deadline_s=1))
    assert [r['outcome'] for r in result['outcomes']]==[want,want]
    assert all(r['answer'] is None and r['effects']==[] for r in result['outcomes'])

def test_empty_suite_rejected(truth,tmp_path):
    s=suite(truth);s['cases']=[]
    with pytest.raises(ValueError,match='empty'):asyncio.run(run_suite(s,runtime=port,store=Host(tmp_path),deadline_s=1))

def test_crash_recovery_no_calls(truth,tmp_path):
    host=Host(tmp_path);s=suite(truth)
    host.prepare(s,[dict(run_id=str(uuid4()),case_id=truth['case_id'],outcome='scheduled')])
    assert recover(host.directory)[0]['outcome']=='unresolved'
    assert recover(host.directory)[0]['outcome']=='unresolved'

def test_sealed_final_requires_frozen_three_arms(truth,tmp_path):
    s=suite(truth);s['cases'][0].update(set_role='sealed_final',pool='golden_core')
    with pytest.raises(ValueError,match='three'):asyncio.run(run_suite(s,runtime=port,store=Host(tmp_path),deadline_s=1))

def test_group_crossing_rejected(truth,tmp_path):
    s=suite(truth);other=deepcopy(s['cases'][0]);other.update(case_id='twin',set_role='promotion_check',pool='golden_core');s['cases'].append(other)
    with pytest.raises(ValueError,match='group'):asyncio.run(run_suite(s,runtime=port,store=Host(tmp_path),deadline_s=1))

def test_replay_is_pure(truth,tmp_path):
    host=Host(tmp_path);asyncio.run(run_suite(suite(truth),runtime=port,store=host,deadline_s=1))
    first=replay(host.directory);second=replay(host.directory)
    assert first==second and first['scheduled']==2

def test_processor_manifests_have_no_retries():
    from railway_engine.evaluation.checkpoint.handlers import processor_manifests
    from railway_engine.jobs.registry import validate_manifest
    manifests=processor_manifests()
    assert {m['processor_key'] for m in manifests}=={'eval.run@1','eval.case@1'}
    for m in manifests:
        validate_manifest(m)
        assert m['max_attempts']==1 and m['retryable_errors']==[]

def test_duplicate_job_reads_receipt_without_runtime():
    from contextlib import contextmanager
    from types import SimpleNamespace
    from railway_engine.evaluation.checkpoint.handlers import execute_job
    receipt={'record_count':2}
    class Jobs:
        @contextmanager
        def connection(self):yield self
        def execute(self,*args):return self
        def fetchone(self):return dict(status='succeeded',result=receipt)
        def heartbeat(self,*args):raise AssertionError('duplicate must return before work')
    ctx=SimpleNamespace(jobs=Jobs(),claim=SimpleNamespace(run={'id':'run'}),request=SimpleNamespace(workspace_id='workspace'))
    assert execute_job(ctx,{})==receipt

def test_killed_job_lease_refuses_execution():
    from contextlib import contextmanager
    from types import SimpleNamespace
    from railway_engine.evaluation.checkpoint.handlers import execute_job
    from railway_engine.jobs.runner import LeaseLost
    class Jobs:
        @contextmanager
        def connection(self):yield self
        def execute(self,*args):return self
        def fetchone(self):return dict(status='running',result=None)
        def heartbeat(self,*args):return False
    ctx=SimpleNamespace(jobs=Jobs(),claim=SimpleNamespace(run={'id':'run'}),request=SimpleNamespace(workspace_id='workspace'))
    with pytest.raises(LeaseLost):execute_job(ctx,{})

def test_killed_job_keeps_outcome_before_publication(truth,tmp_path,monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from railway_engine.evaluation.checkpoint.handlers import execute_job
    from railway_engine.jobs.runner import LeaseLost
    monkeypatch.delenv('RAIL_API_DATABASE_URL',raising=False)
    class Jobs:
        @contextmanager
        def connection(self):yield self
        def execute(self,*args):return self
        def fetchone(self):return dict(status='running',result=None)
        def heartbeat(self,*args):return True
        @contextmanager
        def publication(self,*args):
            raise LeaseLost('synthetic kill before publication')
            yield
    s=suite(truth);host=Host(tmp_path)
    ctx=SimpleNamespace(jobs=Jobs(),claim=SimpleNamespace(run={'id':'run'}),request=SimpleNamespace(workspace_id='workspace'),evaluation_suite=s,evaluation_store=host,evaluation_runtime=port)
    payload=dict(suite='test',corpus_digest=digest(s['corpus']),arm='engine',config_digest=digest(s['arms'][0]),case_ids=[truth['case_id']],repeat=1)
    with pytest.raises(LeaseLost):execute_job(ctx,payload)
    assert len(recover(host.directory))==1
    assert recover(host.directory)[0]['outcome']=='completed'

def test_live_job_is_not_an_authorization_bypass(truth,tmp_path,monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from railway_engine.evaluation.checkpoint.handlers import execute_job
    monkeypatch.delenv('RAIL_API_DATABASE_URL',raising=False)
    class Jobs:
        @contextmanager
        def connection(self):yield self
        def execute(self,*args):return self
        def fetchone(self):return None
        def heartbeat(self,*args):return True
    s=suite(truth);s['arms'][0]['config']['live']=True
    ctx=SimpleNamespace(jobs=Jobs(),claim=SimpleNamespace(run={'id':'run'}),request=SimpleNamespace(workspace_id='workspace'),evaluation_suite=s,evaluation_store=Host(tmp_path),evaluation_runtime=port)
    payload=dict(suite='test',corpus_digest=digest(s['corpus']),arm='engine',config_digest=digest(s['arms'][0]),case_ids=[truth['case_id']],repeat=1)
    with pytest.raises(ValueError,match='live'):execute_job(ctx,payload)

def test_foreign_result_handle_refused(tmp_path):
    from types import SimpleNamespace
    from railway_engine.evaluation.checkpoint.runtime_adapter import EngineStore
    store=EngineStore(tmp_path,api_db=None,eval_db=None,evidence_db=None,actor_id='user',workspace_id='workspace')
    store.serving=SimpleNamespace(read_result=lambda *a:dict(data=[],complete=True,agent_run_id='foreign'))
    with pytest.raises(ValueError,match='foreign'):store.value(dict(agent_run_id='current'),dict(handle='h',row_id='r',column='value'))

# Close U13–U19: narrowed arm composition and durable stopping.
def test_arm_factory_receives_no_truth(truth,tmp_path):
    from contextlib import asynccontextmanager
    received=[]
    @asynccontextmanager
    async def factory(arm,identity,context):
        received.append((arm,identity))
        assert not any(k in identity for k in ('targets','answerable','question','semantic_rubric'))
        yield port
    s=suite(truth);s['arms'].append(dict(id='lexical',config={'live':False},model='synthetic'))
    result=asyncio.run(run_suite(s,arm_factory=factory,store=Host(tmp_path)))
    assert len(received)==4
    assert all(r['outcome']=='completed' for r in result['outcomes'])

def test_sealed_stays_closed_even_with_three_frozen_arms(truth,tmp_path):
    s=suite(truth);s['cases'][0].update(set_role='sealed_final',pool='golden_core')
    s['arms']=[dict(id=a,model='same',frozen=True) for a in ('engine','lexical','third')]
    with pytest.raises(ValueError,match='sealed'):asyncio.run(run_suite(s,runtime=port,store=Host(tmp_path)))

def test_cancellation_journals_remaining_and_propagates(truth,tmp_path):
    calls=[];host=Host(tmp_path)
    async def cancelled(*args,**kwargs):
        calls.append(1)
        raise asyncio.CancelledError()
        yield
    with pytest.raises(asyncio.CancelledError):asyncio.run(run_suite(suite(truth),runtime=cancelled,store=host))
    assert len(calls)==1
    assert [r['outcome'] for r in recover(host.directory)]==['cancelled','cancelled']

def test_unresolved_stops_future_dispatch(truth,tmp_path):
    calls=[]
    class Unknown(Host):
        async def finish(self,*args):return dict(outcome='unresolved',reason='unknown reservation')
    async def runtime(*args,**kwargs):
        calls.append(1)
        async for e in port(*args,**kwargs):yield e
    result=asyncio.run(run_suite(suite(truth),runtime=runtime,store=Unknown(tmp_path)))
    assert len(calls)==1 and len(result['outcomes'])==2
    assert result['outcomes'][1]['outcome']=='cancelled'

def test_finish_deadline_is_bounded(truth,tmp_path):
    class Hung(Host):
        async def finish(self,*args):await asyncio.sleep(10)
    async def run():
        async with asyncio.timeout(2):
            return await run_suite(suite(truth),runtime=port,store=Hung(tmp_path),deadline_s=.02)
    assert asyncio.run(run())['outcomes'][0]['outcome']=='unresolved'

def test_no_attempt_on_live_completion_fails(truth,tmp_path):
    class Empty(Host):
        async def finish(self,*args):return dict(attempt_ids=[],fresh=False)
    s=suite(truth);s['arms'][0]['config']['live']=True
    result=asyncio.run(run_suite(s,runtime=port,store=Empty(tmp_path)))
    assert all(r['outcome']=='failed' for r in result['outcomes'])


def test_replay_rejects_unattributed_or_stale_judgments(truth,tmp_path):
    host=Host(tmp_path);s=suite(truth)
    asyncio.run(run_suite(s,runtime=port,store=host))
    rows=recover(host.directory)
    judgment=dict(run_id=rows[0]['run_id'],case_version=1,answer_sha256='a'*64,rubric_sha256='b'*64,reviewer_id='reviewer',semantic=True,support=None,refusal=None)
    with pytest.raises(ValueError,match='judgment'):replay(host.directory,judgments=[judgment])


def test_explicit_single_lexical_runtime(truth,tmp_path):
    s=suite(truth);s['arms'][0]['id']='lexical'
    result=asyncio.run(run_suite(s,runtime=port,store=Host(tmp_path)))
    assert all(r['outcome']=='completed' for r in result['outcomes'])


def test_multiple_arms_require_factory(truth,tmp_path):
    s=suite(truth);s['arms'].append(dict(id='lexical',config={'live':False},model='synthetic'))
    with pytest.raises(ValueError,match='factory'):
        asyncio.run(run_suite(s,runtime=port,store=Host(tmp_path)))


def test_replay_retains_human_attribution(truth,tmp_path):
    host=Host(tmp_path);s=suite(truth)
    asyncio.run(run_suite(s,runtime=port,store=host))
    row=recover(host.directory)[0];case=s['cases'][0]
    label=dict(run_id=row['run_id'],case_version=case['case_version'],answer_sha256=digest(row['answer']),
        rubric_sha256=digest({k:case[k] for k in ('semantic_rubric','refusal_rubric','required_evidence','acceptable_evidence')}),
        reviewer_id='independent-reviewer',semantic=None,support=None,refusal=True)
    assert replay(host.directory,judgments=[label])['human_judgments']==[label]
