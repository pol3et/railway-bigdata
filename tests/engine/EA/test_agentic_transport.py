"""Explicit tool transcripts replace only the outbound provider."""
import importlib
import pytest


def transport():
    name='railway_engine.evaluation.agentic.transport'
    assert importlib.util.find_spec(name),'scripted transport adapter required'
    return importlib.import_module(name)


def test_transcript_uses_actual_previous_handles_and_never_an_answer_key():
    t=transport().ScriptedTransport([dict(name='render_widget',arguments=dict(
        handle={'$tool_output':0,'path':['result','handle']},preset='table',title=None))])
    result=t(None,dict(input=[dict(type='function_call_output',output='{"result":{"handle":"actual-result"}}')]),deadline=None,cancel=None)
    assert result['tool_call']['arguments']['handle']=='actual-result'
    assert result['usage']==dict(input=1,output=1,cached=0,cache_write=0,reasoning=0)
    with pytest.raises(ValueError,match='exhausted'):t(None,dict(input=[]))


def test_bad_transcript_reference_fails_without_an_invented_handle():
    t=transport().ScriptedTransport([dict(name='render_widget',arguments={'$tool_output':2,'path':['handle']})])
    with pytest.raises(ValueError,match='reference'):t(None,dict(input=[]))


def test_cancelled_provider_keeps_cancellation_visible_to_the_runtime():
    import asyncio
    async def exercise():
        token=asyncio.Event()
        t=transport().ScriptedTransport([dict(error='cancel')])
        with pytest.raises(TimeoutError):await asyncio.to_thread(t,None,dict(input=[]),cancel=token)
        assert token.is_set()
    asyncio.run(exercise())


def test_scripted_composition_keeps_gateway_deadline_choice_and_total_calls(monkeypatch):
    from railway_engine.runtime.loop import ports
    from railway_engine.models.settings import load_settings
    calls=[]
    class Base:
        def __init__(self,*args,**kwargs):
            self.settings=load_settings();self.budget_limits={}
        def complete(self,*args,**kwargs):calls.append((args,kwargs));return {'attempt_id':'id'}
    monkeypatch.setattr(ports,'Gateway',Base)
    with transport().scripted_transport([],subset='pr',campaign='test'):
        g=ports.Gateway()
        for n in range(6):g.complete('analyst',[],[],None,None,{'step':str(n)},'interactive',deadline=123,tool_choice='submit_plan')
        with pytest.raises(ValueError,match='call limit'):g.complete('analyst',[],[],None,None,{'step':'7'},'interactive')
        assert all(args[0]=='eval.case' and args[6]=='batch' for args,kwargs in calls)
        assert all(kwargs['deadline']==123 and kwargs['tool_choice']=='submit_plan' for args,kwargs in calls)
    assert ports.Gateway is Base
