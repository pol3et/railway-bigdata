"""Public action contract, atomic receipts, identity and scope."""
from tests.engine.PA.helpers import approved_call
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
import json
import pytest
from psycopg.types.json import Jsonb
from railway_engine.calculations.contracts import validator
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.tools.workspace.service import WorkspaceTools
from tests.engine.W.helpers import create, rescale


def test_closed_public_contract():
    path=Path('contracts/schema/widget-interaction.schema.json')
    assert path.is_file(), 'Public widget interaction contract is missing'
    schema=json.loads(path.read_text())
    assert {'EditRequest','UndoRequest','Interaction','Reply'} <= schema['$defs'].keys()
    req=dict(conversation_id=str(uuid4()),report_id=str(uuid4()),client_request_id='test',base_version=1,
             render_hash='a'*64,kind='view',preset='table',base_period=None)
    validator('schema/widget-interaction.schema.json#/$defs/EditRequest').validate(req)
    assert not validator('schema/widget-interaction.schema.json#/$defs/EditRequest').is_valid(req|{'context':{}})


def setup(h):
    boot=h.conn.execute('SELECT conv.stream_bootstrap(%s,%s)',
        (Jsonb(h.context),Jsonb(dict(client_request_id=uuid4().hex,title='Synthetic edit')))).fetchone()[0]
    h.context['conversation_id']=boot['conversation_id']
    rid=boot['report_id']
    h.left=h.source([('A','2010','20'),('A','2011','25'),('A','2012','30')])
    service=WidgetVersions(h.conn)
    first=create(service,h)
    full=WorkspaceTools(service).read(h.context,first['spec']['id'])
    return service,full,rid


def action(h, full, rid, **kw):
    return dict(conversation_id=h.context['conversation_id'],report_id=rid,client_request_id=uuid4().hex,
                base_version=full['version']['version'],render_hash=full['presentation']['render_hash'],
                kind='view',preset='table',base_period=None)|kw


def facade(h):
    import railway_engine.api.stream.widget_actions as module
    return module.WidgetActions(h.conn)


def test_receipt_replay_and_changed_identity(h):
    _,first,rid=setup(h); req=action(h,first,rid)
    actions=facade(h)
    result=actions.mutate(h.context,first['spec']['id'],req)
    assert result['ok'],result
    assert result['widget']['version']==2
    count=h.counts()
    assert actions.mutate(h.context,first['spec']['id'],req)==result
    assert h.counts()==count
    conflict=actions.mutate(h.context,first['spec']['id'],req|{'preset':'bar'})
    assert not conflict['ok'] and conflict['error']['code']=='STALE_VERSION'
    assert h.counts()==count


@pytest.mark.parametrize('preset', ['bar', 'table'])
def test_public_single_number_view_switch_and_undo(h, preset):
    service, _, rid = setup(h)
    first = create(service, h, 'key_number', h.source([('AT', '2009-Q4', '30')], frequency='Q'))
    wid = first['spec']['id']
    tools = WorkspaceTools(service)
    full = tools.read(h.context, wid)
    assert set(full['interaction']['allowed_presets']) == {'key_number', 'bar', 'table'}
    actions = facade(h)
    changed = actions.mutate(h.context, wid, action(h, full, rid, preset=preset))
    assert changed['ok'], changed
    assert changed['widget']['version'] == 2
    assert changed['widget']['spec']['view']['preset'] == preset
    request = dict(conversation_id=h.context['conversation_id'], report_id=rid,
                   client_request_id=uuid4().hex, base_version=2,
                   render_hash=changed['interaction']['render_hash'], scope='call')
    undone = actions.mutate(h.context, wid, request, undo=True)
    assert undone['ok'], undone
    assert undone['widget']['version'] == 3
    assert undone['widget']['spec']['view']['preset'] == 'key_number'
    assert service.read(h.context, wid)['version']['spec_hash'] == first['version']['spec_hash']


def test_stale_hash_and_wrong_report_do_not_write(h):
    _,first,rid=setup(h); actions=facade(h); count=h.counts()
    for override,code in [({'render_hash':'0'*64},'STALE_VERSION'),({'report_id':str(uuid4())},'SCOPE_MISMATCH')]:
        result=actions.mutate(h.context,first['spec']['id'],action(h,first,rid,**override))
        assert not result['ok'] and result['error']['code']==code,result
        assert h.counts()==count


def test_interaction_advisory_and_historical_read(h):
    _,first,rid=setup(h); actions=facade(h); wid=first['spec']['id']
    result=actions.mutate(h.context,wid,action(h,first,rid))
    assert result['interaction']['undo']['call']['eligible']
    old=actions.read(h.context,wid,rid,version=1)
    assert old['widget']['version']==1 and old['interaction']['head_version']==2
    assert not old['interaction']['undo']['call']['eligible']
    assert old['interaction']['allowed_presets']==[]


def test_append_and_control_offer_common_bases_without_commit(h):
    service=WidgetVersions(h.conn); first=create(service,h); wid=first['spec']['id']
    second=approved_call(service, 'step_rescale',rescale(wid),h.ctx(1)); assert second['ok']
    right=h.source([('B','2010',None),('B','2015','60'),('B','2023','80')])
    count=h.counts()
    result=approved_call(service, 'step_append',dict(widget_id=wid,position='auto',show=True,handle=right),h.ctx(2))
    assert result['code']=='BASE_MISSING'
    assert result['allowed_values']==['2015','2023']
    assert h.counts()==count
    result=service.control(h.ctx(2,control=True),wid,kind='base_period',preset=None,base_period='2000')
    assert result['code']=='BASE_MISSING'
    assert result['allowed_values']==['2010','2015','2023']
    assert h.counts()==count


def test_dependent_undo_names_intervening_version(h):
    service=WidgetVersions(h.conn); first=create(service,h); wid=first['spec']['id']
    assert approved_call(service, 'step_rescale',rescale(wid),h.ctx(1))['ok']
    assert service.control(h.ctx(2,control=True),wid,kind='view',preset='table',base_period=None)['ok']
    assert approved_call(service, 'step_rescale',rescale(wid,base_period='2015'),h.ctx(3))['ok']
    full=WorkspaceTools(service).read(h.context,wid)
    assert 'interaction' in full
    undo=full['interaction']['undo']
    assert undo['call']['eligible']
    assert undo['turn']['code']=='DEPENDENT_ITEMS'
    assert undo['turn']['dependencies'][0]['version']==3
    assert 'table' in undo['turn']['dependencies'][0]['summary']
    count=h.counts()
    refusal=service.undo(h.ctx(4,control=True,origin='undo'),wid)
    assert 'table' in refusal['message']
    assert h.counts()==count


def test_public_http_limits_receipts_and_scope(database_url,monkeypatch):
    import psycopg
    from fastapi.testclient import TestClient
    from railway_engine.api.stream.http import create_app
    from railway_engine.api.stream.store import Store
    from tests.engine.W.helpers import Harness
    with psycopg.connect(database_url,autocommit=True) as db:
        h=Harness(db); _,full,rid=setup(h)
        scope={k:h.context[k] for k in ('workspace_id','user_id')}
        req=action(h,full,rid); wid=full['spec']['id']
    monkeypatch.setenv('RAIL_WORKSPACE_DATABASE_URL',database_url)
    store=Store(database_url,database_url,**scope)
    with TestClient(create_app(store,origin='http://testserver')) as client:
        route='/api/widgets/'+wid+'/edits'; headers={'origin':'http://testserver'}
        assert client.post(route,json=req).status_code==403
        result=client.post(route,json=req,headers=headers)
        assert result.status_code==200,result.text
        assert client.post(route,json=req,headers=headers).json()==result.json()
        assert client.post(route,json=req|{'context':{}},headers=headers).status_code==400
        assert client.post(route,content=' '*131073,headers=headers).status_code==413
        assert client.post(route,json=req|{'client_request_id':uuid4().hex},headers=headers).status_code==409
        snapshot=client.get('/api/reports/'+rid).json()
        assert snapshot['widgets'][0]['version']==2
        read=client.get('/api/widgets/'+wid,params=dict(conversation_id=req['conversation_id'],report_id=rid))
        assert read.json()['widget']==result.json()['widget']


def test_action_writer_grants_and_reader_denial(h):
    import psycopg
    from psycopg import sql
    _,full,rid=setup(h);req=action(h,full,rid);wid=full['spec']['id']
    role='be_writer_'+uuid4().hex
    h.conn.execute(sql.SQL('CREATE ROLE {} NOLOGIN INHERIT').format(sql.Identifier(role)))
    h.conn.execute(sql.SQL('GRANT rail_widget_writer,rail_step_runner,rail_result_reader TO {} WITH INHERIT TRUE').format(sql.Identifier(role)))
    h.conn.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(role)))
    try:
        result=facade(h).mutate(h.context,wid,req)
        assert result['ok'],result
        with pytest.raises(psycopg.errors.InsufficientPrivilege),h.conn.transaction():
            h.conn.execute('SELECT * FROM serve.widget_action')
    finally:h.conn.execute('RESET ROLE')
    h.conn.execute('SET LOCAL ROLE rail_result_reader')
    try:
        result=facade(h).mutate(h.context,wid,req|{'client_request_id':uuid4().hex})
        assert not result['ok'] and result['error']['code']=='SCOPE_MISMATCH'
    finally:h.conn.execute('RESET ROLE')


def test_concurrent_direct_actions_have_one_winner(database_url):
    import psycopg
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from tests.engine.W.helpers import Harness
    from railway_engine.api.stream.widget_actions import WidgetActions
    with psycopg.connect(database_url,autocommit=True) as db:
        h=Harness(db);_,full,rid=setup(h);wid=full['spec']['id']
        requests=[action(h,full,rid,preset=preset) for preset in ('table','bar')];scope=h.context
    gate=Barrier(2)
    def worker(req):
        with psycopg.connect(database_url,autocommit=True) as db:
            gate.wait(timeout=5);return WidgetActions(db).mutate(scope,wid,req)
    with ThreadPoolExecutor(2) as pool:results=list(pool.map(worker,requests))
    assert sum(r['ok'] for r in results)==1,results
    assert next(r for r in results if not r['ok'])['error']['code']=='STALE_VERSION'
    with psycopg.connect(database_url) as db:
        assert db.execute('SELECT count(*) FROM serve.widget_version WHERE widget_id=%s',(wid,)).fetchone()[0]==2
