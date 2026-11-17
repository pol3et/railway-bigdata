import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
import time
from uuid import UUID

import pytest


def test_chip_dispatch_never_opens_model_ports(monkeypatch):
    from railway_engine.runtime.loop import service, ports as ports_module
    calls = []

    @asynccontextmanager
    async def model_ports(*args, **kwargs):
        raise AssertionError('Model gateway must not initialize for a chip')
        yield

    @asynccontextmanager
    async def data_ports(*args, **kwargs):
        calls.append('data')
        yield SimpleNamespace()

    async def run(self, *args, **kwargs):
        calls.append('dispatch')
        yield {'type': 'test-only'}

    monkeypatch.setattr(service, 'open_ports', model_ports)
    monkeypatch.setattr(ports_module, 'open_explanation_ports', data_ports)
    monkeypatch.setattr(service.Loop, 'run', run)
    ident = lambda n: str(UUID(int=n))
    context = dict(workspace_id=ident(1), user_id=ident(2), conversation_id=ident(3), agent_run_id=ident(4),
        task_id=ident(5), turn_id=ident(5), tool_call_id=None, idempotency_key='chip', origin='chat',
        base_version=None, task=None, source_asof='2026-11-17T00:00:00Z', system_asof='2026-11-17T00:00:00Z')
    request = dict(conversation_id=ident(3), report_id=ident(6), client_request_id='chip',
                   message=None, selection=[], answer_to=None,
                   action=dict(kind='ask_patch', stored_ask_ref={'ask_id': ident(7), 'version': 1}, patch_ref=ident(8)))

    async def execute():
        return [e async for e in service.run_turn(ident(1), ident(3), request, context=context,
                cancel=asyncio.Event(), deadline=time.monotonic()+45)]

    assert asyncio.run(execute()) == [{'type': 'test-only'}]
    assert calls == ['data', 'dispatch']


def test_selection_does_not_capture_statistics_followup():
    from railway_engine.skills.selection import select
    request = dict(message={'text': 'now only EU members'}, selection=[{'widget_id': 'w'}], answer_to=None)
    assert select(request).route == 'statistics'


def test_production_loop_delegates_statistics_with_the_original_turn(monkeypatch):
    from railway_engine.runtime.loop import service, statistics_turn
    from railway_engine.runtime.loop.turn_state import TurnState, BudgetedPorts
    from railway_engine.skills.selection import Selection
    from railway_engine.skills.registry import default_registry
    from railway_engine.runtime.loop.host import request
    ident=lambda n:str(UUID(int=n))
    context=dict(workspace_id=ident(1),user_id=ident(2),conversation_id=ident(3),agent_run_id=ident(4),
        task_id=ident(5),turn_id=ident(5),tool_call_id=None,idempotency_key='wire',origin='chat',
        base_version=None,task=None,source_asof='2026-11-17T00:00:00Z',system_asof='2026-11-17T00:00:00Z')
    message=request(context,'an arbitrary multilingual question','wire')
    turn=TurnState(deadline=time.monotonic()+30,cancel=asyncio.Event())
    selection=Selection(default_registry().skills['statistics'], 'a'*64,'statistics','rule','statistics.fallback')
    monkeypatch.setattr(service,'select',lambda request:selection)
    async def bind(ports,ctx,skill_run):return skill_run
    monkeypatch.setattr(service,'bind_run',bind)
    monkeypatch.setattr(service,'SkillRun',lambda choice:SimpleNamespace(selection=choice))
    async def run(ports,request,ctx,**kwargs):
        assert isinstance(ports,BudgetedPorts) and kwargs['turn'] is turn
        assert ctx is context and request is message
        yield {'type':'delegated'}
    monkeypatch.setattr(statistics_turn,'run_statistics',run)
    async def execute():
        return [e async for e in service.Loop(SimpleNamespace(check=lambda:None,deadline=turn.deadline)).run(
            context['workspace_id'],context['conversation_id'],message,context=context,cancel=turn.cancel,
            deadline=turn.deadline,turn=turn)]
    assert asyncio.run(execute())==[{'type':'delegated'}]


def test_setup_failure_observes_once_with_an_honest_visible_notice(monkeypatch):
    from railway_engine.runtime.loop import service
    from railway_engine.runtime.loop.ports import TurnFailure
    from railway_engine.runtime.loop.host import request
    from railway_engine.calculations.contracts import validator
    ident=lambda n:str(UUID(int=n))
    context=dict(workspace_id=ident(1),user_id=ident(2),conversation_id=ident(3),agent_run_id=ident(4),
        task_id=ident(5),turn_id=ident(5),tool_call_id=None,idempotency_key='outage',origin='chat',
        base_version=None,task=None,source_asof='2026-11-17T00:00:00Z',system_asof='2026-11-17T00:00:00Z')
    @asynccontextmanager
    async def unavailable(*args,**kwargs):
        raise TurnFailure('MODEL_UNAVAILABLE','private detail')
        yield
    monkeypatch.setattr(service,'open_ports',unavailable)
    records=[]
    async def execute():
        return [e async for e in service.run_turn(context['workspace_id'],context['conversation_id'],
            request(context,'new question','outage'),context=context,cancel=asyncio.Event(),
            deadline=time.monotonic()+45,observation_sink=records.append)]
    events=asyncio.run(execute())
    assert events[-1]['data']['finish_reason']=='MODEL_UNAVAILABLE'
    assert any(e['type']=='data-progress' and 'analysis model is unavailable' in e['data']['label'] for e in events)
    assert len(records)==1 and records[0]['events']==events
    assert records[0]['model_calls']==[] and records[0]['tool_calls']==[]
    validator('schema/agentic-observation.schema.json').validate(records[0])


def test_selected_edit_needs_model_switch_but_other_routes_survive():
    from railway_engine.skills.selection import select
    request = dict(message={'text': 'index both to 2015'}, selection=[{'widget_id': 'w'}], answer_to=None)
    assert select(request).route == 'statistics'
    assert select(request | {'message': {'text': 'What sources support this chart?'}}).route == 'sources'


def test_typed_document_continuation_keeps_existing_selection_precedence():
    from railway_engine.skills.selection import select
    request = dict(message={'text': 'document:00000000-0000-4000-8000-000000000012'},
                   selection=[{'widget_id': 'w'}], answer_to='pending-question')
    assert select(request).route == 'edit'


@pytest.mark.parametrize('damage,code', [('empty', 'INVALID_ARGUMENT'), ('large', 'INVALID_ARGUMENT'),
    ('extra', 'INVALID_ARGUMENT'), ('workspace', 'SCOPE_MISMATCH')])
def test_structural_guard_runs_before_model_resources(monkeypatch, damage, code):
    from railway_engine.runtime.loop import service
    ident = lambda n: str(UUID(int=n))
    context = dict(workspace_id=ident(1), user_id=ident(2), conversation_id=ident(3), agent_run_id=ident(4),
        task_id=ident(5), turn_id=ident(5), tool_call_id=None, idempotency_key='guard', origin='chat',
        base_version=None, task=None, source_asof='2026-11-17T00:00:00Z', system_asof='2026-11-17T00:00:00Z')
    request = dict(conversation_id=ident(3), report_id=None, client_request_id='guard',
        message=dict(id=ident(6), text='passengers in Hungary'), selection=[], answer_to=None)
    if damage == 'empty': request['message']['text'] = '   '
    if damage == 'large': request['message']['text'] = 'a' * 20001
    if damage == 'extra': request['client_patch'] = {'geos': []}
    if damage == 'workspace': context['workspace_id'] = ident(9)

    @asynccontextmanager
    async def unopened(*args, **kwargs):
        raise AssertionError('Invalid structure must not open model resources')
        yield

    monkeypatch.setattr(service, 'open_ports', unopened)
    async def execute():
        return [e async for e in service.run_turn(ident(1), ident(3), request, context=context,
            cancel=asyncio.Event(), deadline=time.monotonic()+45)]
    events = asyncio.run(execute())
    assert events[-1]['type'] == 'data-run'
    assert events[-1]['data']['finish_reason'] == code
    assert not any(e['type'] == 'data-widget' for e in events)
