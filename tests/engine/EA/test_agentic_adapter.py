"""The arm admits real turns and journals cancellation before it escapes."""
import asyncio
from dataclasses import asdict
import importlib
from uuid import uuid4
import pytest
from railway_engine.evaluation.agentic.runner import Request
from railway_engine.evaluation.agentic.fixtures import PreparedTurn


def adapter():
    name='railway_engine.evaluation.agentic.adapter'
    assert importlib.util.find_spec(name), 'real runtime adapter required'
    return importlib.import_module(name)


class Store:
    """Only persistence is doubled here; Docker proof exercises its real SQL peer."""
    def __init__(self):self.saved=[];self.claimed=set();self.inputs=[]
    def claim(self,request,identity,run_id):
        key=(request.case_id,request.repeat,request.variant)
        if key in self.claimed:return dict(admitted=False,run_id=run_id)
        self.claimed.add(key);return dict(admitted=True,run_id=run_id)
    async def prepare(self,inputs,*,trial_id):
        self.inputs.append(inputs)
        c=dict(agent_run_id=trial_id,workspace_id=str(uuid4()),conversation_id=str(uuid4()))
        return PreparedTurn(c,dict(message=dict(text=inputs['question'])),inputs['fixture_sha256'],'a'*64)
    def receipts(self,c):return dict(attempts=[],complete=True)
    def finish(self,prepared,events,error):pass
    def persist(self,request,observation,events):self.saved.append((request,observation,events))


def test_real_entry_contract_missing_record_is_unmeasured_and_replay_never_dispatches():
    mod=adapter();store=Store();calls=[]
    async def entry(workspace_id,conversation_id,message,**kwargs):
        calls.append(kwargs)
        yield dict(type='data-run',data=dict(status='completed'))
    arm=mod.RuntimeArm(store,entrypoint=entry)
    req=Request('L1','rail passenger kilometres in AT in 2025','en',None,0)
    observed=arm.evaluate(req)
    assert len(calls)==1 and len(store.saved)==1
    assert observed.turn is None and observed.error=='observation_unavailable'
    assert not {'expected','must_not'} & set(store.inputs[0])
    with pytest.raises(ValueError,match='already claimed'):arm.evaluate(req)
    assert len(calls)==1


def test_cancellation_journals_receipts_and_propagates():
    mod=adapter();store=Store()
    async def entry(*args,**kwargs):
        raise asyncio.CancelledError()
        yield
    arm=mod.RuntimeArm(store,entrypoint=entry)
    with pytest.raises(asyncio.CancelledError):arm.evaluate(Request('cancel','question','en',None,0))
    assert len(store.saved)==1
    assert store.saved[0][1].error=='cancelled'


def test_duplicate_host_record_rejected_without_success():
    from test_agentic_runner import record
    mod=adapter();store=Store()
    async def entry(*args,observation_sink,**kwargs):
        value=record();value['agent_run_id']=kwargs['context']['agent_run_id']
        observation_sink(value);observation_sink(value)
        yield
    observed=mod.RuntimeArm(store,entrypoint=entry).evaluate(Request('dup','question','en',None,0))
    assert observed.error=='ValueError'
    assert observed.turn is None


def test_unresolved_receipt_stops_next_dispatch():
    mod=adapter();store=Store()
    store.receipts=lambda c:dict(complete=False,attempts=[dict(attempt_id=str(uuid4()),usage_known=False,status='timeout',settled_micro_usd=None,latency_ms=2)])
    async def entry(*args,**kwargs):
        yield dict(type='data-run',data=dict(status='failed'))
    arm=mod.RuntimeArm(store,entrypoint=entry)
    assert not arm.evaluate(Request('one','question','en',None,0)).ledger_complete
    with pytest.raises(ValueError,match='unresolved'):arm.evaluate(Request('two','question','en',None,0))


def test_unknown_setup_usage_stops_dispatch_even_when_settled_cost_is_zero():
    mod=adapter();store=Store()
    store.setup_receipts=lambda prepared:[dict(attempt_id=str(uuid4()),usage_known=False,
        settled_micro_usd=0,latency_ms=None)]
    async def entry(*args,**kwargs):
        yield dict(type='data-run',data=dict(status='completed'))
    arm=mod.RuntimeArm(store,entrypoint=entry)
    result=arm.evaluate(Request('setup-one','question','en',None,0))
    assert result.setup_ledger[0]['usage_known'] is False
    with pytest.raises(ValueError,match='unresolved'):
        arm.evaluate(Request('setup-two','question','en',None,0))


def test_evaluation_policy_uses_subset_cap_and_preserves_lower_limits():
    from railway_engine.models.settings import load_settings
    from railway_engine.evaluation.agentic.hosted import evaluation_settings,budget_limits
    original=load_settings()
    assert evaluation_settings(original,subset='full').role('eval.case')['cap_micro_usd']==1000000
    assert evaluation_settings(original,subset='pr').role('eval.case')['cap_micro_usd']==100000
    assert original.role('eval.case')['concurrency']==1
    assert budget_limits('full','campaign',{'scope_cap_micro_usd':70000})['scope_cap_micro_usd']==70000
    assert budget_limits('full','campaign',{})['run_cap_micro_usd']==1000000
    assert evaluation_settings(original).data['caps']==original.data['caps']


def test_terminal_write_failure_still_reads_reserved_receipts():
    mod=adapter();store=Store();read=[]
    def fail(*args):raise RuntimeError('terminal storage failed')
    def receipts(context):
        read.append(context)
        return dict(complete=False,attempts=[dict(attempt_id=str(uuid4()),usage_known=False,
            status='reserved',settled_micro_usd=None,latency_ms=None)])
    store.finish=fail;store.receipts=receipts
    async def entry(*args,**kwargs):
        yield dict(type='data-run',data=dict(status='failed'))
    result=mod.RuntimeArm(store,entrypoint=entry).evaluate(Request('failure','question','en',None,0))
    assert len(read)==1 and len(result.ledger)==1
    assert result.ledger[0]['settled_micro_usd'] is None
    assert result.ledger_complete is False


def test_recorded_runtime_failure_is_visible_to_the_campaign_stop_rule():
    from test_agentic_runner import record
    mod=adapter();store=Store()
    async def entry(*args,observation_sink,**kwargs):
        from railway_engine.runtime.lifecycle import terminal
        run_id=kwargs['context']['agent_run_id']
        value=record();value.update(agent_run_id=run_id,complete=False,terminal_reason='PROVIDER_ERROR')
        event=terminal(run_id,'failed','PROVIDER_ERROR');value['events']=[event]
        observation_sink(value)
        yield event
    result=mod.RuntimeArm(store,entrypoint=entry).evaluate(Request('failed-record','question','en',None,0))
    assert result.error=='PROVIDER_ERROR'
    assert result.turn is not None and result.turn['complete'] is False


def test_partial_timeout_remains_a_campaign_error_with_a_host_record():
    from test_agentic_runner import record
    from railway_engine.runtime.lifecycle import terminal
    mod=adapter();store=Store()
    async def entry(*args,observation_sink,**kwargs):
        run_id=kwargs['context']['agent_run_id']
        value=record();value.update(agent_run_id=run_id,complete=False,terminal_reason='TIMEOUT')
        event=terminal(run_id,'partial','TIMEOUT');value['events']=[event]
        observation_sink(value)
        yield event
    result=mod.RuntimeArm(store,entrypoint=entry).evaluate(Request('partial-timeout','question','en',None,0))
    assert result.error=='TIMEOUT'
    assert result.turn is not None


@pytest.mark.parametrize('failure',[TimeoutError,asyncio.CancelledError])
def test_terminal_host_record_survives_exceptional_generator_exit(failure):
    from test_agentic_runner import record
    mod=adapter();store=Store()
    async def entry(*args,observation_sink,**kwargs):
        value=record();value.update(agent_run_id=kwargs['context']['agent_run_id'],complete=False)
        try:raise failure()
        finally:observation_sink(value)
        yield
    arm=mod.RuntimeArm(store,entrypoint=entry)
    if failure is asyncio.CancelledError:
        with pytest.raises(asyncio.CancelledError):arm.evaluate(Request('cancel-final','question','en',None,0))
    else:arm.evaluate(Request('timeout-final','question','en',None,0))
    assert store.saved[0][1].turn is not None
    assert store.saved[0][1].error in ('cancelled','timed_out')
