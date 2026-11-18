from uuid import uuid4
import psycopg
from psycopg.types.json import Jsonb
import pytest
from infra.containers.test_support import migrated_test_database

@pytest.fixture(scope='module')
def url():
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55430/postgres') as value:
        yield value

def call(db, name, *args):
    return db.execute('SELECT '+name+'('+','.join(['%s']*len(args))+')', tuple(Jsonb(a) if isinstance(a,(dict,list)) else a for a in args)).fetchone()[0]

@pytest.fixture
def setup(url):
    with psycopg.connect(url, autocommit=True) as db:
        c=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
        boot=call(db,'conv.stream_bootstrap',c,dict(client_request_id=str(uuid4()),title='Reports'))
        yield db,c,boot['report_id']

def test_version_zero(setup):
    db,c,rid=setup
    state=call(db,'serve.report_workspace',c,rid)
    assert state['report_version']==0 and state['items']==[] and state['feedback']==[]

def test_receipt_replay_payload_conflict_and_immutability(setup):
    db,c,rid=setup
    p=dict(operation='layout',client_request_id=str(uuid4()),base_version=0,layout=[])
    with db.transaction():
        begun=call(db,'serve.report_action_begin',c,rid,p)
        assert begun['replayed'] is False
        reply={'report_version':1,'layout':[]}
        assert call(db,'serve.report_action_finish',c,rid,p,reply)==reply
    assert call(db,'serve.report_action_begin',c,rid,p)['reply']==reply
    with pytest.raises(psycopg.errors.SerializationFailure):
        call(db,'serve.report_action_begin',c,rid,p | {'base_version':1})
    with pytest.raises(psycopg.Error):
        db.execute('DELETE FROM serve.report_action')

def test_scope_and_role(setup):
    db,c,rid=setup
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        call(db,'serve.report_workspace',c | {'user_id':str(uuid4())},rid)
    db.execute('SET ROLE app_rw')
    try:
        assert call(db,'serve.report_workspace',c,rid)['report_version']==0
        with pytest.raises(psycopg.errors.InsufficientPrivilege): db.execute('SELECT * FROM serve.report_action')
    finally: db.execute('RESET ROLE')
    db.execute('SET ROLE admin_ro')
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege): call(db,'serve.report_workspace',c,rid)
    finally: db.execute('RESET ROLE')

from railway_engine.api.evidence.reports import ReportService, read_workspace
from railway_engine.calculations.contracts import validator
from datetime import UTC,datetime,timedelta
from concurrent.futures import ThreadPoolExecutor

class ScopedStore:
    def __init__(self,url,c): self.url,self.scope=url,c
    def connection(self):
        db=psycopg.connect(self.url,autocommit=True)
        db.execute('SET ROLE app_rw')
        return db

def test_atomic_empty_save_retry_and_concurrent_tabs(url,setup):
    db,c,rid=setup;service=ReportService(ScopedStore(url,c))
    req=dict(client_request_id=str(uuid4()),base_version=0,layout=[])
    assert service.save_layout(rid,req)=={'report_version':1,'layout':[]}
    with pytest.raises(psycopg.errors.SerializationFailure): service.save_layout(rid,req | {'client_request_id':str(uuid4())})
    service.save_layout(rid,req | {'client_request_id':str(uuid4()),'base_version':1})
    assert service.save_layout(rid,req)['report_version']==1
    def save(_):
        try:return service.save_layout(rid,req | {'client_request_id':str(uuid4()),'base_version':2})
        except psycopg.errors.SerializationFailure:return None
    with ThreadPoolExecutor(2) as pool: assert sum(v is not None for v in pool.map(save,range(2)))==1
    assert call(db,'serve.report_workspace',c,rid)['report_version']==3

def test_feedback_lifecycle_association_and_terminal_gate(url,setup):
    db,c,rid=setup;service=ReportService(ScopedStore(url,c))
    cid=call(db,'serve.report_workspace',c,rid)['conversation_id'];c=c | {'conversation_id':cid}
    req=dict(conversation_id=cid,client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Question'),selection=[],answer_to=None,report_id=rid)
    run=call(db,'conv.stream_admit',c,req,datetime.now(UTC)+timedelta(seconds=45))
    fb=dict(client_request_id=str(uuid4()),report_id=rid,run_id=run['run_id'],polarity='like',reason_tags=[],text=None,widget_versions_shown=[])
    with pytest.raises(psycopg.errors.SerializationFailure): service.feedback(fb)
    terminal=dict(seq=1,part_id='end',type='data-run',data=dict(status='partial',finish_reason='test',widget_ids=[],latency_ms=1,first_widget_ms=None,spend_micros=0,budget='settled'))
    call(db,'conv.stream_finish',run['context'],terminal)
    first=service.feedback(fb);assert first['run_id']==run['run_id'] and first['created_at'].endswith('Z')
    service.feedback(fb | {'client_request_id':str(uuid4()),'polarity':'dislike','reason_tags':['wrong_number'],'text':'<script>😀</script>'})
    last=service.feedback(fb | {'client_request_id':str(uuid4()),'polarity':'cleared'})
    assert service.feedback(fb)==first
    assert read_workspace(db,c,rid)['feedback']==[last]
    assert db.execute('SELECT count(*) FROM conv.feedback WHERE conversation_id=%s',(cid,)).fetchone()[0]==3
    with pytest.raises(psycopg.errors.InsufficientPrivilege): service.feedback(fb | {'client_request_id':str(uuid4()),'run_id':str(uuid4())})

def seed_widget(db,c,cid):
    context=c | dict(conversation_id=cid,origin='control',agent_run_id=None,task_id=None,turn_id=None,tool_call_id=None,idempotency_key=str(uuid4()),base_version=None,task=None,source_asof='2026-11-16T00:00:00Z',system_asof='2026-11-16T00:00:00Z')
    wid=call(db,'serve.create_widget',context,'Synthetic layout target')
    payload=dict(edit_id=str(uuid4()),actor='user',summary='Synthetic',spec={'version':2,'view':{'preset':'line'}},schema_version=2,spec_hash='a'*64,data_hash='b'*64,metadata_hash='c'*64,operations=[],inverse_operations=[],coupled_updates=[],item_changes=[],reverts=[],diagnostics=[],result_id=None)
    call(db,'serve.append_widget_version',context,wid,0,payload)
    return str(wid)

def test_geometry_pins_hashes_preserved_and_invalid_save_atomic(url,setup):
    db,c,rid=setup;service=ReportService(ScopedStore(url,c))
    cid=call(db,'serve.report_workspace',c,rid)['conversation_id'];wid=seed_widget(db,c,cid)
    item=dict(item_id=wid,widget_version=1,col=2,row=3,width=5,height=4,breakpoint='desktop')
    req=dict(client_request_id=str(uuid4()),base_version=0,layout=[item])
    assert service.save_layout(rid,req)['layout']==[item]
    assert read_workspace(db,c,rid)['layout']==[item]
    # Removal is now supported and covered separately; malformed geometry/pins still roll back.
    for patch in [dict(layout=[item | {'width':3}]),dict(layout=[item | {'widget_version':2}])]:
        with pytest.raises((ValueError,psycopg.Error)):service.save_layout(rid,req | dict(base_version=1,client_request_id=str(uuid4())) | patch)
    assert read_workspace(db,c,rid)['report_version']==1
    assert db.execute('SELECT data_hash FROM serve.widget_version WHERE widget_id=%s',(wid,)).fetchone()[0]=='b'*64
    assert db.execute('SELECT count(*) FROM serve.report_action WHERE report_id=%s',(rid,)).fetchone()[0]==1

def test_mid_write_failure_rolls_back_snapshot_and_receipt(url,setup,monkeypatch):
    from railway_engine.db.serving import ServingStore
    db,c,rid=setup;service=ReportService(ScopedStore(url,c));original=ServingStore._call
    def fail(self,name,*args):
        if name=='serve.report_action_finish':raise psycopg.OperationalError('synthetic disconnect')
        return original(self,name,*args)
    monkeypatch.setattr(ServingStore,'_call',fail)
    with pytest.raises(psycopg.OperationalError):service.save_layout(rid,dict(client_request_id=str(uuid4()),base_version=0,layout=[]))
    assert call(db,'serve.report_workspace',c,rid)['report_version']==0
    assert db.execute('SELECT count(*) FROM serve.report_action WHERE report_id=%s',(rid,)).fetchone()[0]==0

def test_lock_timeout_no_partial_effect(url,setup):
    db,c,rid=setup;service=ReportService(ScopedStore(url,c))
    with db.transaction():
        db.execute('SELECT id FROM serve.report WHERE id=%s FOR UPDATE',(rid,))
        with pytest.raises((psycopg.errors.QueryCanceled,psycopg.errors.LockNotAvailable)):
            service.save_layout(rid,dict(client_request_id=str(uuid4()),base_version=0,layout=[]))
    assert call(db,'serve.report_workspace',c,rid)['report_version']==0

def test_cross_conversation_widgets_are_rejected(url,setup):
    db,c,rid=setup;service=ReportService(ScopedStore(url,c))
    foreign=call(db,'conv.stream_bootstrap',c,dict(client_request_id=str(uuid4()),title='Other'))
    wid=seed_widget(db,c,foreign['conversation_id'])
    item=dict(item_id=wid,widget_version=1,col=0,row=0,width=6,height=4,breakpoint='desktop')
    with pytest.raises(psycopg.errors.InsufficientPrivilege):service.save_layout(rid,dict(client_request_id=str(uuid4()),base_version=0,layout=[item]))
    assert call(db,'serve.report_workspace',c,rid)['report_version']==0

def test_saved_item_metadata_nonwidgets_and_historical_pins_survive(url,setup):
    db,c,rid=setup;service=ReportService(ScopedStore(url,c));cid=call(db,'serve.report_workspace',c,rid)['conversation_id'];scope=c | {'conversation_id':cid};wid=seed_widget(db,c,cid)
    snapshot=dict(actor='user',origin='control',name=None,note=None,links=[])
    original=[dict(item_key='stable-widget-key',kind='widget',widget_id=wid,widget_version=1,payload={'custom':'keep'},settings={'format':'keep'},layout={'x':0,'y':0,'w':6,'h':4}),dict(item_key='note',kind='note',payload={'text':'Your text'},settings={},layout={})]
    call(db,'serve.save_report_version',scope,rid,0,snapshot,original)
    payload=dict(edit_id=str(uuid4()),actor='user',summary='Synthetic later edit',spec={'version':2,'view':{'preset':'line'}},schema_version=2,spec_hash='d'*64,data_hash='e'*64,metadata_hash='f'*64,operations=[],inverse_operations=[],coupled_updates=[],item_changes=[],reverts=[],diagnostics=[],result_id=None)
    call(db,'serve.append_widget_version',scope | dict(origin='control',idempotency_key=str(uuid4())),wid,1,payload)
    item=dict(item_id=wid,widget_version=1,col=1,row=2,width=6,height=4,breakpoint='desktop')
    service.save_layout(rid,dict(client_request_id=str(uuid4()),base_version=1,layout=[item]))
    items=call(db,'serve.report_workspace',scope,rid)['items'];note=next(i for i in items if i['kind']=='note');w=next(i for i in items if i['kind']=='widget')
    assert note['payload']=={'text':'Your text'} and w['payload']=={'custom':'keep'} and w['settings']=={'format':'keep'} and w['item_key']=='stable-widget-key' and w['widget_version']==1
    assert call(db,'serve.read_report',scope,rid,1)['items'][1]['layout']==original[0]['layout']


def action(head, **fields):
    return dict(expected_head=head, client_request_id=str(uuid4()), **fields)


def published_widget(wid, version=1):
    import json
    from pathlib import Path
    examples=json.loads((Path(__file__).resolve().parents[3]/'contracts/examples/manifest.json').read_text())['examples']
    spec=next(e['instance'] for e in examples if e['name']=='widget')
    spec.update(id=wid,version=version,parent_version=version-1 if version>1 else None)
    return dict(widget_id=wid,version=version,state='ready',slot_id=None,spec=spec,
        render_tables={k:[] for k in ('main','gaps','annotations','endpoints','nodes','links','bands')},cells=[],
        layout_hints=spec['layout_hints'],placement=None,diagnostics=[])


def test_report_list_paging_rename_and_trash_roundtrip(url, setup):
    db,c,rid=setup; service=ReportService(ScopedStore(url,c))
    other=call(db,'conv.stream_bootstrap',c,dict(client_request_id=str(uuid4()),title='Recent'))
    page=service.list_reports(limit=1)
    assert page['schema_version']==1 and page['items'][0]['report_id']==other['report_id']
    assert page['items'][0]['conversation_id']==other['conversation_id']
    assert page['next_cursor']
    assert service.list_reports(limit=1,cursor=page['next_cursor'])['items'][0]['report_id']==rid
    req=action(0,title='Renamed')
    assert service.rename(rid,req)['title']=='Renamed'
    assert service.rename(rid,req)['report_version']==1
    assert service.list_reports(limit=1)['items'][0]['report_id']==rid
    assert service.versions(rid)['items'][0]['reason']=='rename'
    before=call(db,'serve.read_report',c,rid,1)
    trash=action(1)
    assert service.trash(rid,trash)['status']=='trashed'
    assert service.trash(rid,trash)['status']=='trashed'
    assert rid not in [r['report_id'] for r in service.list_reports()['items']]
    assert rid in [r['report_id'] for r in service.list_reports(status='trashed')['items']]
    with pytest.raises(psycopg.errors.InsufficientPrivilege): service.versions(rid)
    assert service.restore_from_trash(rid,action(1))['status']=='active'
    assert call(db,'serve.read_report',c,rid,1)==before
    assert service.rename(rid,action(1,title=''))['title']=='Reports'


def test_remove_restore_pins_immutable_chain_and_repeated_undo_redo(url, setup):
    db,c,rid=setup; service=ReportService(ScopedStore(url,c))
    cid=call(db,'serve.report_workspace',c,rid)['conversation_id']; wid=seed_widget(db,c,cid)
    item=dict(item_id=wid,widget_version=1,col=0,row=0,width=6,height=4,breakpoint='desktop')
    service.save_layout(rid,dict(base_version=0,client_request_id=str(uuid4()),layout=[item]))
    original=call(db,'serve.read_report',c,rid,1)
    removed=service.remove_widget(rid,wid,action(1))
    assert removed['report_version']==2 and removed['layout']==[]
    req=action(2,to_version=1,mode='undo')
    restored=service.restore(rid,req)
    assert restored['report_version']==3 and restored['layout']==[item]
    assert service.restore(rid,req)==restored
    assert call(db,'serve.read_report',c,rid,1)==original
    history=service.versions(rid)
    assert history['redo_to']==2 and history['undo_to']==0
    assert [v['version'] for v in history['items']]==[3,2,1]
    assert history['items'][0]['actor']=='person' and history['items'][0]['reason']=='restore'
    service.restore(rid,action(3,to_version=0,mode='undo'))
    assert service.versions(rid)['redo_to']==3
    assert service.restore(rid,action(4,to_version=3,mode='redo'))['layout']==[item]
    assert service.versions(rid)['redo_to']==2
    assert service.restore(rid,action(5,to_version=2,mode='redo'))['layout']==[]
    assert service.versions(rid)['redo_to'] is None
    service.restore(rid,action(6,to_version=1,mode='revert'))
    service.rename(rid,action(7,title='New branch'))
    assert service.versions(rid)['redo_to'] is None
    assert service.preview(rid,1)['layout']==[item]
    assert service.versions(rid)['head']==8
    with pytest.raises(psycopg.errors.SerializationFailure): service.remove_widget(rid,wid,action(1))
    assert db.execute('SELECT count(*) FROM serve.widget_version WHERE widget_id=%s',(wid,)).fetchone()[0]==1


@pytest.mark.parametrize('operation', ['list_reports','versions','rename','trash','restore_from_trash','restore','remove_widget','preview'])
def test_history_owner_and_workspace_scope(url,setup,operation):
    db,c,rid=setup
    other=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Parser teammate'").fetchone()[0])
    for scope in [c | {'user_id':other}, c | {'workspace_id':str(uuid4())}]:
        service=ReportService(ScopedStore(url,scope))
        args={'list_reports':(), 'versions':(rid,), 'rename':(rid,action(0,title='No')), 'trash':(rid,action(0)),
              'restore_from_trash':(rid,action(0)), 'restore':(rid,action(0,to_version=0,mode='revert')),
              'remove_widget':(rid,str(uuid4()),action(0)), 'preview':(rid,0)}[operation]
        if operation=='list_reports' and scope['workspace_id']==c['workspace_id']:
            assert getattr(service,operation)(*args)['items']==[]
        else:
            with pytest.raises(psycopg.errors.InsufficientPrivilege): getattr(service,operation)(*args)


def test_report_http_lifecycle_and_conflict(url,setup):
    from fastapi.testclient import TestClient
    from railway_engine.api.stream.http import create_app
    db,c,rid=setup
    client=TestClient(create_app(ScopedStore(url,c),origin='http://testserver'),raise_server_exceptions=False)
    headers={'origin':'http://testserver'}
    assert client.get('/api/reports').status_code==200
    assert client.patch(f'/api/reports/{rid}',json=action(0,title='HTTP'),headers=headers).status_code==200
    for suffix in ['versions','versions/0']:
        assert client.get(f'/api/reports/{rid}/{suffix}').status_code==200
    for suffix in ['trash','restore-from-trash']:
        assert client.post(f'/api/reports/{rid}/{suffix}',json=action(1),headers=headers).status_code==200
    response=client.post(f'/api/reports/{rid}/restore',json=action(0,to_version=0,mode='revert'),headers=headers)
    assert response.status_code==409
    assert response.json()==dict(code='STALE_HEAD',expected_head=0,actual_head=1)
    assert client.post(f'/api/reports/{rid}/restore',json=action(1,to_version=0,mode='revert'),headers=headers).status_code==200
    response=client.post(f'/api/reports/{rid}/items/{uuid4()}/remove',json=action(2),headers=headers)
    assert response.status_code==404
    cid=call(db,'serve.report_workspace',c,rid)['conversation_id']; wid=seed_widget(db,c,cid)
    item=dict(item_id=wid,widget_version=1,col=0,row=0,width=6,height=4,breakpoint='desktop')
    response=client.put(f'/api/reports/{rid}/layout',json=dict(expected_head=2,client_request_id=str(uuid4()),layout=[item]),headers=headers)
    assert response.status_code==200
    response=client.post(f'/api/reports/{rid}/items/{wid}/remove',json=action(3),headers=headers)
    assert response.status_code==200 and response.json()['layout']==[]
    from railway_engine.calculations.contracts import validator
    validator('schema/report-history.schema.json#/$defs/Snapshot').validate(response.json())
    validator('schema/report-history.schema.json').validate(client.get(f'/api/reports/{rid}/versions').json())
    validator('schema/report-list.schema.json').validate(client.get('/api/reports').json())


def test_published_content_records_versions_and_active_run_blocks_restore(url,setup):
    db,c,rid=setup; service=ReportService(ScopedStore(url,c))
    cid=call(db,'serve.report_workspace',c,rid)['conversation_id']; wid=seed_widget(db,c,cid)
    req=dict(conversation_id=cid,client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Question'),selection=[],answer_to=None,report_id=rid)
    run=call(db,'conv.stream_admit',c,req,datetime.now(UTC)+timedelta(seconds=45))
    event=dict(seq=1,part_id='w:widget',type='data-widget',data=published_widget(wid))
    call(db,'conv.stream_append',run['context'],event,None)
    history=service.versions(rid)
    assert history['head']==1 and history['items'][0]['actor']=='assistant'
    assert history['items'][0]['reason']=='assistant_edit' and history['items'][0]['origin']=='chat'
    assert service.list_reports(limit=1)['items'][0]['running'] is True
    with pytest.raises(psycopg.errors.SerializationFailure): service.restore(rid,action(1,to_version=0,mode='undo'))
    terminal=dict(seq=2,part_id='end',type='data-run',data=dict(status='partial',finish_reason='test',widget_ids=[wid],latency_ms=1,first_widget_ms=1,spend_micros=0,budget='settled'))
    call(db,'conv.stream_finish',run['context'],terminal)
    assert service.restore(rid,action(1,to_version=0,mode='undo'))['layout']==[]


def test_layout_put_can_remove_and_records_typed_reason(url,setup):
    db,c,rid=setup; service=ReportService(ScopedStore(url,c)); cid=call(db,'serve.report_workspace',c,rid)['conversation_id']; wid=seed_widget(db,c,cid)
    item=dict(item_id=wid,widget_version=1,col=0,row=0,width=6,height=4,breakpoint='desktop')
    service.save_layout(rid,dict(base_version=0,client_request_id=str(uuid4()),layout=[item]))
    assert service.save_layout(rid,dict(expected_head=1,client_request_id=str(uuid4()),layout=[]))['layout']==[]
    assert service.versions(rid)['items'][0]['reason']=='remove'


def test_content_edits_restore_exact_pins_and_preserve_custom_title(url,setup):
    db,c,rid=setup; service=ReportService(ScopedStore(url,c)); cid=call(db,'serve.report_workspace',c,rid)['conversation_id']; wid=seed_widget(db,c,cid)
    service.rename(rid,action(0,title='My title'))
    req=dict(conversation_id=cid,client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Raw question'),selection=[],answer_to=None,report_id=rid)
    run=call(db,'conv.stream_admit',c,req,datetime.now(UTC)+timedelta(seconds=45))
    call(db,'conv.stream_append',run['context'],dict(seq=1,part_id='ud:reading',type='data-understood',data=dict(text='Rail passengers: Austria',stored_ask_ref={'ask_id':str(uuid4()),'version':1},not_applied=[],focus_claim_ids=[])),None)
    first=published_widget(wid)
    call(db,'conv.stream_append',run['context'],dict(seq=2,part_id='w:widget',type='data-widget',data=first),None)
    terminal=dict(seq=3,part_id='end',type='data-run',data=dict(status='partial',finish_reason='test',widget_ids=[wid],latency_ms=1,first_widget_ms=1,spend_micros=0,budget='settled'))
    call(db,'conv.stream_finish',run['context'],terminal)
    assert service.preview(rid,2)['title']=='My title'
    assert service.rename(rid,action(2,title=''))['title']=='Rail passengers: Austria'
    ctx=c | {'conversation_id':cid,'origin':'control','idempotency_key':str(uuid4())}
    payload=dict(edit_id=str(uuid4()),actor='user',summary='Change view',spec={'version':2,'view':{'preset':'bar'}},schema_version=2,spec_hash='d'*64,data_hash='e'*64,metadata_hash='f'*64,operations=[],inverse_operations=[],coupled_updates=[],item_changes=[],reverts=[],diagnostics=[],result_id=None)
    call(db,'serve.append_widget_version',ctx,wid,1,payload)
    request=dict(report_id=rid,conversation_id=cid,client_request_id=ctx['idempotency_key'],widget_id=wid)
    call(db,'serve.widget_action_begin',ctx,request)
    second=published_widget(wid,2)
    call(db,'serve.widget_action_finish',ctx,ctx['idempotency_key'],{'ok':True,'widget':second})
    assert service.versions(rid)['head']==4
    assert service.preview(rid,4)['widgets']==[second]
    restored=service.restore(rid,action(4,to_version=2,mode='revert'))
    assert restored['widgets']==[first] and restored['layout'][0]['widget_version']==1
    assert service.preview(rid,4)['widgets']==[second]


def test_legacy_receipt_without_report_versions_is_readable(url,setup):
    db,c,rid=setup; cid=call(db,'serve.report_workspace',c,rid)['conversation_id']; wid=seed_widget(db,c,cid)
    ctx=c | {'conversation_id':cid,'origin':'control','idempotency_key':str(uuid4())}
    request=dict(report_id=rid,conversation_id=cid,client_request_id=ctx['idempotency_key'],widget_id=wid)
    call(db,'serve.widget_action_begin',ctx,request)
    first=published_widget(wid)
    # Simulate a receipt written before the new publication trigger existed.
    db.execute('ALTER TABLE serve.widget_action DISABLE TRIGGER report_control_publication')
    try: call(db,'serve.widget_action_finish',ctx,ctx['idempotency_key'],{'ok':True,'widget':first})
    finally: db.execute('ALTER TABLE serve.widget_action ENABLE TRIGGER report_control_publication')
    assert call(db,'serve.report_widgets',c,rid)==[first]


def test_direct_db_grants_and_stale_head_are_enforced(url,setup):
    db,c,rid=setup
    db.execute('SET ROLE app_rw')
    try:
        result=call(db,'serve.report_manage',c,rid,action(0,operation='rename',title='DB title'))
        assert result['report_version']==1
        with pytest.raises(psycopg.errors.SerializationFailure): call(db,'serve.report_manage',c,rid,action(0,operation='rename',title='Stale'))
        with pytest.raises(psycopg.errors.InsufficientPrivilege): db.execute('SELECT * FROM serve.report_version')
        with pytest.raises(psycopg.errors.InsufficientPrivilege): call(db,'serve._report_scope',c,rid)
    finally: db.execute('RESET ROLE')
    db.execute('SET ROLE admin_ro')
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege): call(db,'serve.report_history',c,rid)
        with pytest.raises(psycopg.errors.InsufficientPrivilege): call(db,'serve.report_manage',c,rid,action(1,operation='trash'))
    finally: db.execute('RESET ROLE')


def test_restore_snapshot_keeps_conversation_and_replays_exact_receipt(url,setup):
    from railway_engine.api.stream.store import Store
    db,c,rid=setup; service=ReportService(ScopedStore(url,c)); store=Store(url,url,**c)
    cid=call(db,'serve.report_workspace',c,rid)['conversation_id']
    service.rename(rid,action(0,title='First'))
    def turn(text):
        req=dict(conversation_id=cid,client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text=text),selection=[],answer_to=None,report_id=rid)
        run=call(db,'conv.stream_admit',c,req,datetime.now(UTC)+timedelta(seconds=45))
        terminal=dict(seq=1,part_id='end',type='data-run',data=dict(status='partial',finish_reason='test',widget_ids=[],latency_ms=1,first_widget_ms=None,spend_micros=0,budget='settled'))
        call(db,'conv.stream_finish',run['context'],terminal)
    turn('Keep this conversation')
    before=store.snapshot(rid)
    req=action(1,to_version=0,mode='undo')
    restored=service.restore(rid,req)
    for key in ('user_messages','parts','feedback','cursors','active_run_ids','conversation_id'):
        assert restored[key]==before[key]
    validator('schema/report-history.schema.json#/$defs/Snapshot').validate(restored)
    turn('A later conversation turn')
    assert service.restore(rid,req)==restored


def test_legacy_versions_without_history_metadata_restore_by_base_alias(url,setup):
    db,c,rid=setup; service=ReportService(ScopedStore(url,c))
    db.execute('ALTER TABLE serve.report_version DISABLE TRIGGER report_version_defaults')
    try: call(db,'serve.save_report_version',c,rid,0,dict(actor='user',origin='control'),[])
    finally: db.execute('ALTER TABLE serve.report_version ENABLE TRIGGER report_version_defaults')
    old=call(db,'serve.read_report',c,rid,1)
    assert old['reason'] is None and old['undo_versions'] is None
    history=service.versions(rid)
    assert history['undo_to']==0 and history['items'][0]['reason']=='layout'
    restored=service.restore(rid,dict(base_version=1,to_version=0,mode='undo',client_request_id=str(uuid4())))
    assert restored['report_version']==2 and restored['layout']==[]
    assert call(db,'serve.read_report',c,rid,1)==old
