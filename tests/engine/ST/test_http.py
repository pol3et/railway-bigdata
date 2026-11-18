import asyncio
import importlib.util
from pathlib import Path
from uuid import uuid4
import time

import psycopg
import pytest
from fastapi.testclient import TestClient
from railway_engine.api.stream.http import create_app, terminal
from railway_engine.api.stream.store import Store

spec=importlib.util.spec_from_file_location('st_db_cases',Path(__file__).resolve().parents[3]/'db/tests/ST/test_stream.py')
fixtures=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixtures)
url=fixtures.url

@pytest.fixture
def store(url):
    with psycopg.connect(url,autocommit=True) as db:
        c=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
    return Store(url,url,**c)


def request(store):
    boot=store.bootstrap(dict(client_request_id=str(uuid4()),title='Browser test'))
    return dict(conversation_id=boot['conversation_id'],report_id=boot['report_id'],client_request_id=str(uuid4()),
        message=dict(id=str(uuid4()),text='Compare rail passengers'),selection=[],answer_to=None)


async def quick(ws,cv,msg,*,context,cancel,deadline):
    yield terminal(context['agent_run_id'],'completed','test')


def test_http_replay_frame_origin_and_bounds(store):
    req=request(store)
    with TestClient(create_app(store,quick,origin='http://testserver')) as client:
        assert client.post('/api/chat',json=req).status_code==403
        headers={'origin':'http://testserver'}
        response=client.post('/api/chat',json=req,headers=headers)
        assert response.status_code==200 and response.headers['x-vercel-ai-ui-message-stream']=='v1'
        assert '"type":"start"' in response.text and '"type":"finish"' in response.text and 'id: 1' in response.text
        assert client.post('/api/chat',json=req,headers=headers).text==response.text
        run=response.headers['x-run-id']
        assert client.get(f'/api/runs/{run}/events?after_seq=2').status_code==400
        assert 'id: 1' not in client.get(f'/api/runs/{run}/events?after_seq=1').text
        assert client.post('/api/chat',content='x'*131073,headers=headers).status_code==400
        snap=client.get('/api/reports/'+req['report_id']).json()
        assert snap['user_messages'][0]['id']==req['message']['id']
        assert len(snap['parts'])==1


def test_silent_runtime_finishes_and_retry_has_new_run(store):
    async def silent(*args,**kwargs):
        if False: yield None
    with TestClient(create_app(store,silent,origin='http://testserver')) as client:
        req=request(store);headers={'origin':'http://testserver'}
        first=client.post('/api/chat',json=req,headers=headers)
        assert 'RUNTIME_ENDED' in first.text
        second=client.post('/api/chat',json=req | {'client_request_id':str(uuid4()),'message':{'id':str(uuid4()),'text':req['message']['text']}},headers=headers)
        assert first.headers['x-run-id']!=second.headers['x-run-id']


def test_producer_survives_no_subscriber_and_stop_is_unique(store):
    async def work(*args,context,cancel,deadline,**kwargs):
        await asyncio.sleep(.1)
        yield terminal(context['agent_run_id'],'completed','test')
    async def exercise():
        from railway_engine.api.stream.http import Supervisor
        host=Supervisor(store,work)
        admission=store.admit(request(store));host.start(admission)
        await asyncio.sleep(.2)
        assert not store.read(admission['run_id'])['active']
        assert len(store.read(admission['run_id'])['events'])==1
        other=store.admit(request(store));host.start(other)
        store.cancel(other['run_id']);store.cancel(other['run_id'])
        host.signals[other['run_id']].set()
        await asyncio.sleep(.2)
        events=store.read(other['run_id'])['events']
        assert len(events)==1 and events[0]['event']['data']['status']=='cancelled'
        await host.shutdown()
    asyncio.run(exercise())


def test_runtime_finalizer_runs_before_host_terminal(store):
    from railway_engine.api.stream.http import Supervisor
    import contextvars
    state=contextvars.ContextVar('generator_scope',default=False)
    closed=[]
    async def runtime(*args,context,**kwargs):
        token=state.set(True)
        try: yield terminal(context['agent_run_id'],'completed','test')
        finally:
            state.reset(token)
            closed.append(True)
    async def exercise():
        host=Supervisor(store,runtime);a=store.admit(request(store));host.start(a)
        await host.tasks[a['run_id']]
        assert closed==[True]
    asyncio.run(exercise())


def test_preflight_requires_effective_non_superuser_roles(store):
    from railway_engine.api.stream.store import verify_role
    with store.connection() as db:
        with pytest.raises(ValueError,match='Superuser'):
            verify_role(db,['app_rw'])
        with db.transaction():
            db.execute('SET LOCAL ROLE app_rw')
            verify_role(db,['app_rw'])
            with pytest.raises(ValueError,match='capability'):
                verify_role(db,['rail_agent_writer'])


@pytest.mark.parametrize('scripted',[False,True])
def test_public_model_configuration_never_contains_loader_state(store,monkeypatch,scripted):
    # Configuration-only test, with synthetic credentials and no gateway call.
    monkeypatch.setenv('RAIL_MODEL_PROFILE','scripted' if scripted else 'hosted')
    monkeypatch.setenv('RAIL_MODEL_NOTICE','Scripted model · no real model call' if scripted else '')
    monkeypatch.setenv('RAIL_HOSTED_MODEL','scripted-test' if scripted else 'gpt-6-luna')
    monkeypatch.setenv('RAIL_HOSTED_ENV_FILE','/run/owner-credentials')
    monkeypatch.setenv('RAIL_HOSTED_API_KEY','synthetic-private-value')
    with TestClient(create_app(store,quick,origin='http://testserver')) as client:
        response=client.get('/api/configuration')
        assert response.status_code==200
        assert response.json()==dict(model_notice='Scripted model · no real model call' if scripted else '',model='scripted-test' if scripted else 'gpt-6-luna')
        assert 'synthetic-private-value' not in response.text and 'owner-credentials' not in response.text
