"""Chip admission never selects a skill or opens a model gateway."""
import asyncio
import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from railway_engine.api.stream import http
from railway_engine.api.stream.ask_store import AskStore, PatchError
from railway_engine.runtime.lifecycle import terminal

spec=importlib.util.spec_from_file_location('stored_ask_db_cases',Path(__file__).resolve().parents[3]/'db/tests/ST/test_asks.py')
cases=importlib.util.module_from_spec(spec);spec.loader.exec_module(cases)
url=cases.url
saved=cases.saved


@pytest.fixture
def quiet_maintenance(monkeypatch):
    async def idle(*args): await asyncio.Event().wait()
    monkeypatch.setattr(http,'reconcile_loop',idle)


def test_no_skill_or_gateway_during_admission_and_apply(saved,monkeypatch):
    from railway_engine.skills import selection
    from railway_engine.models import gateway
    calls=[]
    def unavailable(*args,**kwargs):
        calls.append(True)
        raise AssertionError('Model/skill initialization is unavailable')
    monkeypatch.setattr(selection,'select',unavailable)
    monkeypatch.setattr(gateway,'Gateway',unavailable)
    db,store,who,ref,off=saved
    before=db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]
    request=cases.req(who.context,who.report_id,ref,off)
    admission=store.admit(request)
    assert admission['patched_ask']['geos'][0]['id']=='HU'
    assert AskStore(db).apply_patch(ref,off['patch_id'],cases.caller(admission['context'],who.report_id))==admission['patched_ask']
    assert calls==[] and db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]==before
    assert store.snapshot(who.report_id)['user_messages'][-1]['text']==off['label']
    assert store.read(admission['run_id'])['request']==request


@pytest.mark.parametrize('code',list(http_status := {
    'UNAVAILABLE':404,'STALE_VERSION':409,'REQUEST_CONFLICT':409,'RUN_ACTIVE':409,
    'INVALID_ARGUMENT':400,'CANCELLED':409,'TIMEOUT':504,'STORAGE_UNAVAILABLE':503,'UNSUPPORTED_ASK_VERSION':409,
}))
def test_chip_http_errors_are_typed_before_runtime_selection(monkeypatch,code,quiet_maintenance):
    from test_ask_protocol import chip_request
    class Stub:
        def config(self): return {}
    async def maintenance(store,operation,**kwargs):
        if operation=='admit': return PatchError(code).result()
        return []
    monkeypatch.setattr(http,'maintenance',maintenance)
    monkeypatch.setattr(http,'select_runtime',lambda *a: (_ for _ in ()).throw(AssertionError('must admit first')))
    with TestClient(http.create_app(Stub(),origin='http://testserver')) as client:
        response=client.post('/api/chat',json=chip_request(),headers={'origin':'http://testserver'})
    assert response.status_code==http_status[code]
    assert response.json()==PatchError(code).result()


def test_invalid_chip_http_has_safe_error(monkeypatch,quiet_maintenance):
    from test_ask_protocol import chip_request
    class Stub:
        def config(self):return {}
    async def maintenance(*args,**kwargs):return []
    monkeypatch.setattr(http,'maintenance',maintenance)
    with TestClient(http.create_app(Stub(),origin='http://testserver')) as client:
        req=chip_request();req['action']['patch']={'geos':[]}
        response=client.post('/api/chat',json=req,headers={'origin':'http://testserver'})
    assert response.status_code==400 and response.json()==PatchError('INVALID_ARGUMENT').result()


@pytest.mark.parametrize('failure,code',[(TimeoutError('private diagnostic'),'TIMEOUT'),(RuntimeError('private diagnostic'),'STORAGE_UNAVAILABLE')])
def test_chip_worker_transport_errors_are_safe(monkeypatch,quiet_maintenance,failure,code):
    from test_ask_protocol import chip_request
    class Stub:
        def config(self):return {}
    async def maintenance(store,operation,**kwargs):
        if operation=='admit':raise failure
        return []
    monkeypatch.setattr(http,'maintenance',maintenance)
    with TestClient(http.create_app(Stub(),origin='http://testserver')) as client:
        response=client.post('/api/chat',json=chip_request(),headers={'origin':'http://testserver'})
    assert response.status_code==PatchError(code).status and response.json()==PatchError(code).result()


def test_http_click_reaches_recording_compiler_without_model(saved,monkeypatch):
    db,store,who,ref,off=saved
    from railway_engine.models import gateway
    calls=[];compiled=[]
    def absent(*args,**kwargs):
        calls.append(True)
        raise RuntimeError('provider absent')
    monkeypatch.setattr(gateway,'Gateway',absent)
    async def recorded(ws,cv,message,*,context,cancel,deadline):
        assert message['message'] is None
        patched=AskStore(db).apply_patch(ref,off['patch_id'],cases.caller(context,who.report_id))
        compiled.append(patched)
        yield terminal(context['agent_run_id'],'completed','recording-compiler')
    with TestClient(http.create_app(store,recorded,origin='http://testserver')) as client:
        req=cases.req(who.context,who.report_id,ref,off)
        response=client.post('/api/chat',json=req,headers={'origin':'http://testserver'})
        again=client.post('/api/chat',json=req,headers={'origin':'http://testserver'})
    assert response.status_code==200 and response.text==again.text
    assert len(compiled)==1 and compiled[0]['geos'][0]['id']=='HU' and calls==[]
