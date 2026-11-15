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
    for patch in [dict(layout=[item | {'width':3}]),dict(layout=[item | {'widget_version':2}]),dict(layout=[])]:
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
