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
