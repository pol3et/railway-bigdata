"""Scoped stored Asks and atomic click receipts on disposable PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from infra.containers.test_support import migrated_test_database
from railway_engine.api.stream.ask_store import AskStore, Caller, PatchError
from railway_engine.api.stream.store import Store
from railway_engine.runtime.lifecycle import terminal


@pytest.fixture(scope='module')
def url():
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as value:
        yield value


def sql(db,name,*args):
    return db.execute('SELECT conv.'+name+'('+','.join(['%s']*len(args))+')',tuple(Jsonb(a) if isinstance(a,(dict,list)) else a for a in args)).fetchone()[0]


def ask():
    return dict(schema='ask/2',skill='statistics',measures=[{'metric':'rail.passenger_km','from':{'heard':'passenger distance'}}],
                geos=[{'id':'AT','from':{'heard':'Austria'}}],geo_set=None,highlight=[],
                period={'from':'2020','to':'2022','origin':{'heard':'2020 to 2022'}},frequency={'value':'A','origin':{'default':'annual'}},
                publisher=None,steps=[],outputs=[{'show':'series'}],missing='keep_gaps',not_applied=[])


def pipeline(value=None):
    return SimpleNamespace(ask=value or ask(),sha256='a'*64,snapshot_sha256='b'*64,rules_sha256='c'*64,understood_as='Passenger distance in Austria',not_applied=[])


def offer(patch=None,**overrides):
    patch={} if patch is None else patch
    return dict(patch_id=str(uuid4()),kind='alternative',label='Use Hungary',patch_format='ask-field-merge/1',patch=patch,
                validation='compiled',proof=[dict(patch=patch,pipeline_sha256='d'*64,snapshot_sha256='b'*64,observed_cells=1)]) | overrides


def caller(c,report,**kwargs):
    return Caller(context=c,report_id=report,deadline=time.monotonic()+45,cancel=threading.Event(),**kwargs)


def req(c,report,ref,off,identity=None):
    return dict(conversation_id=c['conversation_id'],report_id=report,client_request_id=identity or str(uuid4()),
                message=None,selection=[],answer_to=None,action=dict(kind='ask_patch',stored_ask_ref=ref,patch_ref=off['patch_id']))


@pytest.fixture
def saved(url):
    with psycopg.connect(url,autocommit=True) as db:
        scope=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
                   user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
        store=Store(url,url,**scope)
        boot=store.bootstrap(dict(client_request_id=str(uuid4()),title='Stored Ask'))
        text=dict(**boot,client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Passenger distance in Austria 2020 to 2022'),selection=[],answer_to=None)
        a=store.admit(text);c=a['context']; report=boot['report_id']; who=caller(c,report)
        off=offer({'geos':[{'id':'HU','from':{'default':'alternative'}}]})
        with db.transaction():
            db.execute('SET LOCAL ROLE rail_agent_writer')
            ref=AskStore(db).publish(who,report,pipeline(),dict(question=text['message']['text'],trusted_context={}),[off])
        sql(db,'stream_finish',c,terminal(a['run_id'],'completed','test'))
        yield db,store,who,ref,off


def test_publish_load_reopen_and_apply(saved,url):
    db,store,who,ref,off=saved
    with psycopg.connect(url,autocommit=True) as reopened:
        record=AskStore(reopened).load(ref,who)
        assert record['ask']==ask() and record['offers'][0]['patch']==off['patch']
        assert record['compile_context']['question']=='Passenger distance in Austria 2020 to 2022'
        patched=AskStore(reopened).apply_patch(ref,off['patch_id'],who)
        assert patched['geos'][0]['id']=='HU' and patched['missing']=='keep_gaps'
        assert AskStore(reopened).load(ref,who)['ask']==ask()
    snapshot=store.snapshot(who.report_id)
    assert any(p['part']['type']=='data-understood' for p in snapshot['parts'])


@pytest.mark.parametrize('field',['workspace_id','conversation_id','user_id','report_id'])
def test_wrong_scope_is_indistinguishable_from_unknown(saved,field):
    db,_,who,ref,off=saved
    bad=caller(who.context | ({field:str(uuid4())} if field!='report_id' else {}),str(uuid4()) if field=='report_id' else who.report_id)
    for result in [AskStore(db).load(ref,bad),AskStore(db).apply_patch(ref,off['patch_id'],bad)]:
        assert result['error']['code']=='UNAVAILABLE'


def test_disabled_user_and_unknown_patch(saved):
    db,_,who,ref,off=saved
    assert AskStore(db).apply_patch(ref,str(uuid4()),who)['error']['code']=='UNAVAILABLE'
    with db.transaction(force_rollback=True):
        db.execute("UPDATE app.user_account SET status='disabled' WHERE id=%s",(who.context['user_id'],))
        assert AskStore(db).load(ref,who)['error']['code']=='UNAVAILABLE'


def test_receipt_replay_is_exact_even_after_replacement(saved):
    db,store,who,ref,off=saved
    request=req(who.context,who.report_id,ref,off)
    a=store.admit(request); again=store.admit(request)
    assert a['run_id']==again['run_id'] and again['replayed']
    clicker=caller(a['context'],who.report_id)
    patched=AskStore(db).apply_patch(ref,off['patch_id'],clicker)
    assert patched==a['patched_ask']
    with db.transaction():
        newref=AskStore(db).publish(clicker,who.report_id,pipeline(),dict(question='replacement',trusted_context={}),[off],replace_ref=ref)
    assert newref==ref | {'version':2}
    assert store.admit(request)['patched_ask']==patched
    assert AskStore(db).apply_patch(ref,off['patch_id'],clicker)==patched
    different=request | {'action':request['action'] | {'patch_ref':str(uuid4())}}
    assert store.admit(different)['error']['code']=='REQUEST_CONFLICT'
    assert store.admit(request | {'client_request_id':str(uuid4())})['error']['code']=='STALE_VERSION'
    assert AskStore(db).apply_patch(ref,off['patch_id'],who)['error']['code']=='STALE_VERSION'


def test_child_does_not_stale_its_parent(saved):
    db,store,who,ref,off=saved
    request=req(who.context,who.report_id,ref,off);a=store.admit(request)
    child=AskStore(db).publish(caller(a['context'],who.report_id),who.report_id,pipeline(a['patched_ask']),
                              dict(question='original',trusted_context={}),[],parent_ref=ref)
    assert child['ask_id']!=ref['ask_id'] and child['version']==1
    store.finish(a['context'],terminal(a['run_id'],'completed','test'))
    assert store.admit(request | {'client_request_id':str(uuid4())})['patched_ask']==a['patched_ask']


@pytest.mark.parametrize('duplicate',[True,False])
def test_concurrent_clicks_and_no_orphan_receipts(saved,url,duplicate):
    db,store,who,ref,off=saved
    request=req(who.context,who.report_id,ref,off)
    barrier=threading.Barrier(2)
    def click(i):
        barrier.wait()
        return store.admit(request if duplicate or i==0 else request | {'client_request_id':str(uuid4())})
    with ThreadPoolExecutor(2) as pool: results=list(pool.map(click,range(2)))
    if duplicate:
        assert results[0]['run_id']==results[1]['run_id']
        assert sum(r['replayed'] for r in results)==1
    else:
        assert sum('run_id' in r for r in results)==1
        assert next(r['error']['code'] for r in results if 'error' in r)=='RUN_ACTIVE'
    assert db.execute('SELECT count(*) FROM conv.ask_action WHERE conversation_id=%s',(who.context['conversation_id'],)).fetchone()[0]==1


def test_transaction_rolls_back_admission_when_patch_validation_fails(saved,monkeypatch):
    import railway_engine.api.stream.ask_store as module
    db,store,who,ref,off=saved
    request=req(who.context,who.report_id,ref,off)
    original=module.merge_patch
    monkeypatch.setattr(module,'merge_patch',lambda *args:{'schema':'invalid'})
    assert store.admit(request)['error']['code']=='INVALID_ARGUMENT'
    assert db.execute('SELECT count(*) FROM conv.agent_run WHERE conversation_id=%s AND client_request_id=%s',(who.context['conversation_id'],request['client_request_id'])).fetchone()[0]==0
    monkeypatch.setattr(module,'merge_patch',original)
    assert 'run_id' in store.admit(request)


def test_database_rejects_receiptless_admission(saved):
    db,_,who,ref,off=saved
    with pytest.raises(psycopg.Error):
        with db.transaction():
            sql(db,'stream_admit_ask',who.context,req(who.context,who.report_id,ref,off),datetime.now(UTC)+timedelta(seconds=45))
    assert db.execute('SELECT count(*) FROM conv.ask_action WHERE conversation_id=%s',(who.context['conversation_id'],)).fetchone()[0]==0


def test_cancellation_deadline_and_late_publication(saved):
    db,store,who,ref,off=saved
    cancelled=caller(who.context,who.report_id);cancelled.cancel.set()
    assert AskStore(db).apply_patch(ref,off['patch_id'],cancelled)['error']['code']=='CANCELLED'
    expired=caller(who.context,who.report_id);expired.deadline=time.monotonic()-1
    assert AskStore(db).apply_patch(ref,off['patch_id'],expired)['error']['code']=='TIMEOUT'
    assert store.admit(req(who.context,who.report_id,ref,off),cancel=cancelled.cancel)['error']['code']=='CANCELLED'
    with pytest.raises(PatchError) as failure:
        AskStore(db).publish(who,who.report_id,pipeline(),dict(question='late',trusted_context={}),[])
    assert failure.value.code=='CANCELLED'


def test_lock_timeout_is_bounded_and_retry_identity_survives(saved,url):
    db,store,who,ref,off=saved;request=req(who.context,who.report_id,ref,off)
    with psycopg.connect(url,autocommit=True) as locker,locker.transaction():
        locker.execute('SELECT 1 FROM conv.conversation WHERE id=%s FOR UPDATE',(who.context['conversation_id'],))
        start=time.monotonic();failure=store.admit(request,deadline=time.monotonic()+.2)
        assert failure['error']['code']=='TIMEOUT' and time.monotonic()-start<2
    assert 'run_id' in store.admit(request)


def test_wrong_database_role_and_direct_tables_denied(saved):
    db,_,who,ref,off=saved
    for role in ['app_rw','rail_agent_writer']:
        with db.transaction(force_rollback=True):
            db.execute('SET LOCAL ROLE '+role)
            assert AskStore(db).load(ref,who)['ask']==ask()
            for table in ['ask_head','ask_version','ask_patch','ask_action']:
                with pytest.raises(psycopg.errors.InsufficientPrivilege),db.transaction(): db.execute('SELECT * FROM conv.'+table)
    with db.transaction(force_rollback=True):
        db.execute('SET LOCAL ROLE app_rw')
        with pytest.raises(psycopg.errors.InsufficientPrivilege),db.transaction():
            sql(db,'stream_admit_ask',who.context,req(who.context,who.report_id,ref,off),datetime.now(UTC)+timedelta(seconds=45))


def test_admission_uses_only_runtime_role_capabilities(saved,url):
    from psycopg.conninfo import make_conninfo
    db,_,who,ref,off=saved
    api=make_conninfo(url,options='-c role=app_rw')
    agent=make_conninfo(url,options='-c role=rail_agent_writer')
    store=Store(api,agent,who.context['workspace_id'],who.context['user_id'])
    admission=store.admit(req(who.context,who.report_id,ref,off))
    assert admission['patched_ask']['geos'][0]['id']=='HU'
    assert store.read(admission['run_id'])['active']
    with store.connection() as reader:
        assert not reader.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]
        assert AskStore(reader).load(ref,caller(admission['context'],who.report_id))['ask']==ask()
    store.finish(admission['context'],terminal(admission['run_id'],'completed','runtime-roles'))
    assert not store.read(admission['run_id'])['active']


def test_null_arrays_empty_patch_and_schema_valid_incomplete_undo(saved):
    db,store,who,ref,off=saved
    a=store.admit(req(who.context,who.report_id,ref,off));current=caller(a['context'],who.report_id)
    undo=offer({'geos':[],'geo_set':None},kind='undo',validation='needs_question',proof=[offer()['proof'][0],offer()['proof'][0]])
    identity=offer({})
    new=AskStore(db).publish(current,who.report_id,pipeline(),dict(question='Original Austria',trusted_context={}),[undo,identity])
    assert AskStore(db).apply_patch(new,undo['patch_id'],current)['geos']==[]
    assert AskStore(db).apply_patch(new,undo['patch_id'],current)['geo_set'] is None
    assert AskStore(db).apply_patch(new,identity['patch_id'],current)==ask()


def test_offer_from_other_answer_cannot_apply(saved):
    db,store,who,ref,off=saved;a=store.admit(req(who.context,who.report_id,ref,off));current=caller(a['context'],who.report_id)
    other=offer();new=AskStore(db).publish(current,who.report_id,pipeline(),dict(question='Original',trusted_context={}),[other])
    assert AskStore(db).apply_patch(ref,other['patch_id'],current)['error']['code']=='UNAVAILABLE'
    assert AskStore(db).apply_patch(new,off['patch_id'],current)['error']['code']=='UNAVAILABLE'


def test_receipt_replay_revalidates_scope(saved):
    db,store,who,ref,off=saved;request=req(who.context,who.report_id,ref,off)
    store.admit(request)
    db.execute('SELECT admin.trash_conversation(%s,%s,%s,%s)',
               (Jsonb(who.context),who.context['conversation_id'],uuid4(),'Synthetic scope test'))
    assert store.admit(request)['error']['code']=='UNAVAILABLE'


def test_unsupported_historical_schema_is_typed(saved):
    db,_,who,ref,_=saved
    future=dict(ask_id=str(uuid4()),version=1)
    with db.transaction(force_rollback=True):
        db.execute('INSERT INTO conv.ask_head VALUES(%s,%s,%s,%s,1)',(who.context['workspace_id'],who.context['conversation_id'],who.report_id,future['ask_id']))
        db.execute("INSERT INTO conv.ask_version(workspace_id,conversation_id,ask_id,version,origin_run_id,mode,ask,compile_context,pipeline_sha256,snapshot_sha256,rules_sha256,contract_digest) SELECT workspace_id,conversation_id,%s,version,origin_run_id,mode,ask || '{\"schema\":\"ask/future\"}'::jsonb,compile_context,pipeline_sha256,snapshot_sha256,rules_sha256,contract_digest FROM conv.ask_version WHERE ask_id=%s",(future['ask_id'],ref['ask_id']))
        assert AskStore(db).load(future,who)['error']['code']=='UNSUPPORTED_ASK_VERSION'


def test_parent_reference_is_enforced_by_scoped_foreign_key(saved):
    db,_,who,ref,_=saved;child=str(uuid4())
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with db.transaction(force_rollback=True):
            db.execute('INSERT INTO conv.ask_head VALUES(%s,%s,%s,%s,1)',(who.context['workspace_id'],who.context['conversation_id'],who.report_id,child))
            db.execute('INSERT INTO conv.ask_version(workspace_id,conversation_id,ask_id,version,origin_run_id,parent_ref,mode,ask,compile_context,pipeline_sha256,snapshot_sha256,rules_sha256,contract_digest) SELECT workspace_id,conversation_id,%s,version,origin_run_id,%s,mode,ask,compile_context,pipeline_sha256,snapshot_sha256,rules_sha256,contract_digest FROM conv.ask_version WHERE ask_id=%s',
                       (child,Jsonb(dict(ask_id=str(uuid4()),version=1)),ref['ask_id']))


def test_publish_and_event_failure_roll_back_together(saved,monkeypatch):
    import railway_engine.api.stream.ask_store as module
    db,store,who,ref,off=saved;a=store.admit(req(who.context,who.report_id,ref,off))
    before=db.execute('SELECT count(*) FROM conv.ask_head').fetchone()[0]
    monkeypatch.setattr(module,'client_part',lambda *args: (_ for _ in ()).throw(ValueError('injected event validation failure')))
    with pytest.raises(PatchError): AskStore(db).publish(caller(a['context'],who.report_id),who.report_id,pipeline(),dict(question='q',trusted_context={}),[])
    assert db.execute('SELECT count(*) FROM conv.ask_head').fetchone()[0]==before


def test_deferred_publish_guard_rejects_cancellation_before_commit(saved):
    db,store,who,ref,off=saved;a=store.admit(req(who.context,who.report_id,ref,off))
    before=db.execute('SELECT count(*) FROM conv.ask_head').fetchone()[0]
    with pytest.raises(psycopg.Error):
        with db.transaction():
            AskStore(db).publish(caller(a['context'],who.report_id),who.report_id,pipeline(),dict(question='q',trusted_context={}),[])
            sql(db,'stream_cancel',a['context'],a['run_id'])
    assert db.execute('SELECT count(*) FROM conv.ask_head').fetchone()[0]==before


def test_host_cancellation_after_admit_rolls_back_run_and_receipt(saved,monkeypatch):
    import railway_engine.api.stream.ask_store as module
    db,store,who,ref,off=saved;cancel=threading.Event();original=module.merge_patch
    def merge(*args):
        cancel.set()
        return original(*args)
    monkeypatch.setattr(module,'merge_patch',merge)
    request=req(who.context,who.report_id,ref,off)
    assert store.admit(request,cancel=cancel)['error']['code']=='CANCELLED'
    assert db.execute('SELECT count(*) FROM conv.agent_run WHERE conversation_id=%s AND client_request_id=%s',(who.context['conversation_id'],request['client_request_id'])).fetchone()[0]==0


def test_other_owned_conversation_report_and_run_are_not_interchangeable(saved):
    db,store,who,ref,off=saved
    other=store.bootstrap(dict(client_request_id=str(uuid4()),title='Other report'))
    bad=caller(who.context | {'conversation_id':other['conversation_id']},other['report_id'])
    assert AskStore(db).load(ref,bad)['error']['code']=='UNAVAILABLE'
    assert store.admit(req(who.context,other['report_id'],ref,off))['error']['code']=='UNAVAILABLE'
    with pytest.raises(PatchError) as failure: AskStore(db).publish(bad,other['report_id'],pipeline(),dict(question='q',trusted_context={}),[])
    assert failure.value.code=='UNAVAILABLE'


def test_oversized_version_is_invalid_argument_not_storage_outage(saved):
    db,store,who,ref,off=saved
    too_large=ref | {'version':10**30}
    assert AskStore(db).load(too_large,who)['error']['code']=='INVALID_ARGUMENT'
    assert store.admit(req(who.context,who.report_id,too_large,off))['error']['code']=='INVALID_ARGUMENT'


@pytest.mark.parametrize('limit',['ask','patch','count','bundle','question','duplicate'])
def test_publication_limits(saved,limit):
    db,_,who,_,off=saved;value=ask();offers=[offer()];context=dict(question='q',trusted_context={})
    if limit=='ask':
        value['geos']=[{'id':'X'*240,'from':{'heard':'Y'*240}}]*100
        value['references']=[{'id':'X'*240,'from':{'heard':'Y'*240}}]*40
    elif limit=='patch':offers=[offer({'geos':[{'id':'X'*240,'from':{'heard':'Y'*240}}]*40})]
    elif limit=='count':offers=[offer() for _ in range(129)]
    elif limit=='bundle':context['trusted_context']={'large':['x'*1048577]}
    elif limit=='question':context['question']='x'*20001
    elif limit=='duplicate':offers=[off,off]
    with pytest.raises(PatchError) as failure:AskStore(db).publish(who,who.report_id,pipeline(value),context,offers)
    assert failure.value.code=='INVALID_ARGUMENT'


@pytest.mark.parametrize('change', [
    {'proof':[]}, {'proof':[dict(patch={},pipeline_sha256='a'*64,snapshot_sha256='b'*64,observed_cells=0)]},
    {'patch_format':'application/merge-patch+json'}, {'label':'x'*2001}, {'patch':{'evil':1}},
    {'validation':'needs_question','kind':'suggestion'}, {'patch':{'geos':[{'id':'X'*240,'from':{'heard':'Y'*240}}]*100}},
])
def test_invalid_offers_rejected_before_any_write(saved,change):
    db,_,who,_,_=saved
    with pytest.raises(PatchError) as failure: AskStore(db).publish(who,who.report_id,pipeline(),dict(question='q',trusted_context={}),[offer() | change])
    assert failure.value.code=='INVALID_ARGUMENT'
