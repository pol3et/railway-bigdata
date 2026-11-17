import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
import time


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
    request = dict(message=None, selection=[], answer_to=None,
                   action=dict(kind='ask_patch', stored_ask_ref={'ask_id': 'stored', 'version': 1}, patch_ref='patch'))

    async def execute():
        return [e async for e in service.run_turn('w', 'c', request, context={'agent_run_id': 'r'},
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
