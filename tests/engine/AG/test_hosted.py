from types import SimpleNamespace

import pytest

from railway_engine.evaluation.agentic.hosted import HostedArm, evaluation_settings
from railway_engine.evaluation.agentic.runner import Observation, Request
from railway_engine.models.settings import load_settings


def test_evaluation_roles_are_isolated():
    original=load_settings()
    configured=evaluation_settings(original)
    assert configured.role('eval.case')['concurrency']==4
    assert configured.role('eval.case')['calls_per_day']==4000
    assert original.role('eval.case')['concurrency']==1
    assert configured.role('analyst')==original.role('analyst')
    assert evaluation_settings(configured).version == configured.version


def test_hosted_is_opt_in_and_ledger_driven():
    class Gateway:
        profile=SimpleNamespace(name='hosted',model_id='gpt-6-luna',reasoning_effort='low')
        settings=load_settings()
        budget_limits={}
        def complete(self,*args,**kwargs):
            assert args[0]=='eval.case'
            return dict(attempt_id='attempt-1',output='model text is not a cost receipt')
    def skill(request, model):
        model.complete([],None,None,dict(kind='eval',step='plan'))
        return Observation(route='statistics',status='ask')
    def ledger(ids):
        assert ids==['attempt-1']
        return [dict(attempt_id='attempt-1',settled_micro_usd=17,latency_ms=42)]
    with pytest.raises(ValueError,match='enabled'):
        HostedArm(Gateway(),skill,ledger,enabled=False)
    arm=HostedArm(Gateway(),skill,ledger,enabled=True)
    observed=arm.evaluate(Request('test','question','en',None,0))
    assert observed.ledger[0]['settled_micro_usd']==17
    assert arm.gateway.budget_limits['run_cap_micro_usd']==100000


def test_hosted_role_call_limit_and_wrong_model_are_rejected():
    gateway=SimpleNamespace(profile=SimpleNamespace(name='hosted',model_id='other',reasoning_effort='low'),settings=load_settings(),budget_limits={})
    with pytest.raises(ValueError,match='luna'):
        HostedArm(gateway,None,None,enabled=True)


def test_failed_admissions_also_count_toward_turn_limit():
    calls=[]
    class Gateway:
        profile=SimpleNamespace(name='hosted',model_id='gpt-6-luna',reasoning_effort='low')
        settings=load_settings()
        budget_limits={}
        def complete(self,*args,**kwargs):
            calls.append(1)
            raise RuntimeError('admission rejected')
    def skill(request,model):
        for _ in range(10):
            try: model.complete([],None,None,{'step':'test'})
            except (RuntimeError,ValueError): pass
        return Observation()
    arm=HostedArm(Gateway(),skill,lambda ids:[],enabled=True)
    arm.evaluate(Request('test','question','en',None,0))
    assert len(calls)==6
