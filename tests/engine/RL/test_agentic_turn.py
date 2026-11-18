"""Full statistics control flow, with scoped storage/publication ports isolated."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
import time
from uuid import UUID

import pytest

from railway_engine.runtime.loop.turn_state import TurnState
from railway_engine.runtime.loop.observation import ObservationBuilder
from railway_engine.runtime.loop.ports import TurnFailure


def test_provider_failure_emits_one_terminal_observation_and_never_executes(monkeypatch):
    from railway_engine.runtime.loop import statistics_turn
    records=[]; executions=[]
    async def plan(*args,**kwargs):
        turn=kwargs['turn'];turn.model('plan')
        raise TurnFailure('MODEL_UNAVAILABLE','Unavailable')
    async def no_base(*args,**kwargs): return None
    monkeypatch.setattr(statistics_turn,'plan_statistics',plan)
    monkeypatch.setattr(statistics_turn,'selected_reading',no_base)
    class Ports:
        def check(self,reserve=0):pass
        def observe(self,record):records.append(record)
        async def execute_statistics(self,*args):executions.append(args)
    context={'agent_run_id':str(UUID(int=1))}
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    observation=ObservationBuilder(context['agent_run_id'],turn,heard='question')
    async def run():
        return [e async for e in statistics_turn.run_statistics(Ports(),dict(message={'text':'question'},selection=[],action=None),
            context,turn=turn,observation=observation,skill_run=SimpleNamespace(skill=SimpleNamespace(
                id='statistics',version='1.0',operations=(),rules=(),pins_sha256='a'*64)))]
    events=asyncio.run(run())
    assert events[-1]['type']=='data-run' and events[-1]['data']['finish_reason']=='MODEL_UNAVAILABLE'
    notice=next(e for e in events if e['type']=='data-progress' and e['data']['status']=='failed')
    assert notice['data']['label']=='The analysis model is unavailable. Saved options do not need the model.'
    assert len(records)==1 and records[0]['terminal_reason']=='MODEL_UNAVAILABLE'
    assert records[0]['events']==events and not executions


def test_cancel_before_planning_produces_no_model_or_execution(monkeypatch):
    from railway_engine.runtime.loop import statistics_turn
    records=[]
    async def forbidden(*args,**kwargs): raise AssertionError('Cancellation must stop planning')
    monkeypatch.setattr(statistics_turn,'plan_statistics',forbidden)
    context={'agent_run_id':str(UUID(int=1))}
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event());turn.cancel.set()
    raw=SimpleNamespace(check=lambda reserve=0:None,observe=records.append)
    async def run():
        return [e async for e in statistics_turn.run_statistics(raw,dict(message={'text':'question'},selection=[],action=None),
            context,turn=turn,skill_run=SimpleNamespace(skill=SimpleNamespace(
                id='statistics',version='1.0',operations=(),rules=(),pins_sha256='a'*64)))]
    events=asyncio.run(run())
    assert events[-1]['data']['status']=='cancelled'
    assert len(records)==1 and records[0]['model_calls']==[] and records[0]['tool_calls']==[]


def test_unexpected_port_failure_still_terminates_and_observes_once(monkeypatch):
    from railway_engine.runtime.loop import statistics_turn
    records=[]
    async def fail(*args,**kwargs):raise RuntimeError('private backend detail')
    monkeypatch.setattr(statistics_turn,'selected_reading',fail)
    context={'agent_run_id':str(UUID(int=1))}
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    raw=SimpleNamespace(check=lambda reserve=0:None,observe=records.append)
    skill=SimpleNamespace(skill=SimpleNamespace(id='statistics',version='1.0',operations=(),rules=(),pins_sha256='a'*64))
    async def run():
        return [e async for e in statistics_turn.run_statistics(raw,dict(message={'text':'question'},selection=[],action=None),
            context,turn=turn,skill_run=skill)]
    events=asyncio.run(run())
    assert events[-1]['data']['finish_reason']=='CHECK_FAILED'
    assert len(records)==1 and 'private backend detail' not in str(events)


def test_closing_generator_after_progress_still_observes_cancellation_once():
    from railway_engine.runtime.loop import statistics_turn
    records=[]
    context={'agent_run_id':str(UUID(int=1))}
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    raw=SimpleNamespace(check=lambda reserve=0:None,observe=records.append)
    skill=SimpleNamespace(skill=SimpleNamespace(id='statistics',version='1.0',operations=(),rules=(),pins_sha256='a'*64))
    async def run():
        generator=statistics_turn.run_statistics(raw,dict(message={'text':'question'},selection=[],action=None),
            context,turn=turn,skill_run=skill)
        assert (await anext(generator))['type']=='data-progress'
        await generator.aclose()
    asyncio.run(run())
    assert len(records)==1 and records[0]['terminal_reason']=='CANCELLED'
    assert not records[0]['complete']


@pytest.mark.parametrize('chip',[False,True])
@pytest.mark.parametrize('unheld',[False,True])
def test_scripted_ranking_turn_uses_real_decode_compile_execution_and_observation(monkeypatch,chip,unheld):
    from railway_engine.runtime.loop import statistics_turn
    from railway_engine.runtime.loop.publication import selected_outputs, answer_projection
    from railway_engine.runtime.loop.presentation import presentation_parts
    from railway_engine.runtime.loop.offers import attach_actions
    from railway_engine.ask.compile import compile_ask
    from railway_engine.ask.execute import execute_pipeline
    from railway_engine.ask.catalogue import ReferenceData
    from railway_engine.ask.wire import encode_ask
    from railway_engine.rules.types import EXECUTABLE_OPERATIONS
    from railway_engine.api.stream.ask_store import validate_publish
    from railway_engine.runtime.loop.chips import LoadedAction
    from railway_engine.calculations.contracts import validator
    from tests.engine.AP.fixtures import ask, snapshot, TERRITORIES, Q2
    data=snapshot(); reference=ReferenceData(territories=TERRITORIES)
    value=ask(2)
    if unheld:
        value['not_applied']=[dict(text='Russia',why='territory_not_held')]
    question=Q2+' compared with Russia' if unheld else Q2
    records=[]; executed=[]; published=[]; sequence=iter(range(20,100))
    async def no_base(*args,**kwargs):return None
    monkeypatch.setattr(statistics_turn,'selected_reading',no_base)
    async def load(*args,**kwargs):
        return LoadedAction(value,value,question,{},dict(ask_id=str(UUID(int=900)),version=1),[])
    monkeypatch.setattr(statistics_turn,'load_action',load)
    class Ports:
        def __init__(self):
            self.replies=[dict(name='catalogue_search',arguments={'lookups':[{'text':'rail passenger kilometres','kind':'metric'}]}),
                          dict(name='submit_plan',arguments=dict(ask=encode_ask(value),patch=None,base_ref=None))]
            self.results={}
        def check(self,reserve=0):pass
        def observe(self,record):records.append(record)
        async def record(self,ctx,seq,name,args):return ctx|{'tool_call_id':str(UUID(int=seq+100))}
        async def planning_context(self,ctx):
            return SimpleNamespace(catalogue=data,lookup_data={},lookup_sha256='b'*64)
        async def complete(self,messages,tools,ctx,step,**kwargs):
            assert not chip,'A chip must never call a model'
            assert kwargs==dict(phase='plan',tool_choice='required')
            return dict(tool_call=self.replies.pop(0)|dict(call_id=str(UUID(int=next(sequence)))),
                        model_attempt_id=str(UUID(int=next(sequence))),cost={'settled':0})
        async def catalogue_lookup(self,ctx,name,args):
            return dict(results=[lookup|dict(candidates=[]) for lookup in args['lookups']])
        async def preview_statistics(self,ctx,value,**kwargs):
            pipeline=compile_ask(value,data,reference=reference,**kwargs)
            return SimpleNamespace(pipeline=pipeline,snapshot=data)
        async def compile_statistics(self,ctx,value,**kwargs):
            pipeline=(await self.preview_statistics(ctx,value,**kwargs)).pipeline
            self.manifest={'pipeline':pipeline.sha256};self.manifest_handle=pipeline.sha256
            return SimpleNamespace(pipeline=pipeline,snapshot=data,manifest_handle=pipeline.sha256)
        async def execute_statistics(self,ctx,frozen):
            assert self.manifest['pipeline']==frozen.pipeline.sha256
            assert self.manifest_handle==frozen.manifest_handle
            answer=execute_pipeline(frozen.pipeline,data,None)
            executed.append(answer)
            def save(result,kind,index):
                handle=str(UUID(int=index+1000))
                self.results[handle]=dict(handle=handle,kind=kind,data=result['table'],columns=result['columns'],
                    render_tables=dict(label='Rail passenger kilometres',source_metadata={'value_field':'value'},
                        cell_lineage=result['cell_lineage'],pipeline_sha256=frozen.pipeline.sha256))
                return result|dict(handle=handle)
            return SimpleNamespace(answer=answer,sources=[save(r,'stats_query',i) for i,r in enumerate(answer['sources'])],
                steps=[save(r,'analysis',i+10) for i,r in enumerate(answer['steps'])],references=[])
    raw=Ports()
    class Publisher:
        def __init__(self,ports):
            self.events=[];self.widgets=[];self.results=[];self.first_widget_ms=None;self.focus_claim_ids=[]
        async def publish_statistics(self,ctx,frozen,stored,*,turn):
            self.results=[raw.results[item['handle']] for item in selected_outputs(frozen.pipeline,stored)]
            answer,self.focus_claim_ids=answer_projection(frozen.pipeline,self.results,[],status=stored.answer['status'])
            return answer
    monkeypatch.setattr(statistics_turn,'StatisticsPublisher',Publisher)
    async def reading(ports,request,ctx,pipeline,offers,compile_context,*,turn,**kwargs):
        validate_publish(pipeline,compile_context,[o['stored'] for o in offers])
        published.append(pipeline)
        ref=dict(ask_id=str(UUID(int=500)),version=1)
        parts=presentation_parts(pipeline,ref,attach_actions(offers,ref),focus_claim_ids=kwargs.get('focus_claim_ids',()))
        prefixes={'data-understood':'ud:','data-corrections':'cr:','data-assumptions':'as:','data-suggestions':'sg:'}
        if kwargs.get('answer') is not None:
            parts['data-answer']=kwargs['answer']
            prefixes['data-answer']='a:'
        return ref,[turn.event(kind,value,prefixes[kind]+ctx['agent_run_id']) for kind,value in parts.items()]
    monkeypatch.setattr(statistics_turn,'publish_reading',reading)
    context={'agent_run_id':str(UUID(int=1))}
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    skill=SimpleNamespace(skill=SimpleNamespace(id='statistics',version='1.1',operations=EXECUTABLE_OPERATIONS,
        rules=('plan',),pins_sha256='a'*64,recipes=()),instructions='Use the typed statistics tools.')
    async def run():
        return [e async for e in statistics_turn.run_statistics(raw,dict(message=None if chip else {'text':question},selection=[],
            action={'kind':'ask_patch'} if chip else None),
            context,turn=turn,skill_run=skill)]
    events=asyncio.run(run())
    assert events[-1]['data']['status']==('partial' if unheld else 'completed'),events[-1]
    assert len(executed)==1 and len(published)==1
    assert 'EU27_2020' not in published[0].geos
    assert len(turn.models)==(0 if chip else 2) and len(turn.tools)==(3 if chip else 4)
    assert len(records)==1 and records[0]['events']==events
    if unheld:
        answer=next(e['data'] for e in events if e['type']=='data-answer')
        assert answer['claims'] and any(c['scope']=='Russia' and c['state']=='not_covered' for c in answer['coverage'])
        assert not any(e['type']=='data-question' for e in events)
    validator('schema/agentic-observation.schema.json').validate(records[0])
    understood=next(e for e in events if e['type']=='data-understood')
    assert len(understood['data']['focus_claim_ids'])==2


def test_edit_switch_keeps_preflight_budget_and_appends_attribution(monkeypatch):
    from railway_engine.runtime.loop.statistics_turn import edit_switch
    from railway_engine.runtime.loop.turn_state import BudgetedPorts
    from railway_engine.skills import registry,run as skill_runs
    from railway_engine.runtime.loop import edit
    calls=[];selections=[]
    bundle=SimpleNamespace(id='widget-edit',version='1.0',digest='a'*64,
        manifest={'status':'active','tools':{'profile':'edit'}})
    monkeypatch.setattr(registry,'default_registry',lambda:SimpleNamespace(skills={'widget-edit':bundle},digest='b'*64))
    async def bind(ports,context,skill_run):
        selections.append(skill_run.record())
        return skill_run
    monkeypatch.setattr(skill_runs,'bind_run',bind)
    class Ports:
        def check(self,reserve=0):pass
        async def complete(self,messages,tools,ctx,step):
            calls.append(step)
            return {'cost':{'settled':1}}
    async def delegated(ports,request,context,cancel,deadline,**kwargs):
        for _ in range(5):await ports.complete([],[],context,0)
        yield dict(seq=1,type='data-run',data={'status':'completed','finish_reason':'edited'},part_id='r:test')
    monkeypatch.setattr(edit,'run',delegated)
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    first=turn.model('plan');turn.receipt(first,{'cost':{'settled':2}})
    turn.sequence()
    async def execute():
        return [event async for event in edit_switch(BudgetedPorts(Ports(),turn),{}, {},turn)]
    events=asyncio.run(execute())
    assert selections[0]['selection']['chain_index']==1
    assert selections[0]['selection']['rule']=='statistics.wrong_skill'
    assert calls==[1,2,3,4,5] and len(turn.models)==6 and turn.switches==1
    assert events[0]['seq']==2 and events[0]['data']['spend_micros']==7
