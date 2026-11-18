"""Durable fetch receipts using real PostgreSQL, with synthetic held offers."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from railway_engine.acquisition.requests import FetchService
from railway_engine.jobs import JobContext
from railway_engine.jobs.bootstrap import setup


@pytest.fixture
def offered(jobs, identity):
    """Minimal immutable rows; offer authorization is tested separately via SQL."""
    setup(jobs)
    with jobs.connection() as db:
        scope = dict(workspace_id=str(identity.workspace_id), user_id=str(identity.user_id))
        boot = db.execute('SELECT conv.stream_bootstrap(%s,%s) AS value',
            (Jsonb(scope), Jsonb(dict(client_request_id=str(uuid4()), title='Synthetic fetch offer')))).fetchone()['value']
        ctx = replace(identity, conversation_id=UUID(boot['conversation_id']))
        request = dict(conversation_id=boot['conversation_id'], report_id=boot['report_id'],
            client_request_id=str(uuid4()), message=dict(id=str(uuid4()),text='Synthetic fetch source'), selection=[], answer_to=None)
        turn = db.execute('SELECT conv.stream_admit(%s,%s,%s) AS value',
            (Jsonb(scope), Jsonb(request), datetime.now(UTC)+timedelta(seconds=45))).fetchone()['value']['context']
        source = db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic fetch','document') RETURNING id",(uuid4().hex,)).fetchone()['id']
        link = db.execute("INSERT INTO acq.link_ref(url,host,origin,locator) VALUES ('https://public.example/fetch.pdf','public.example','registry_candidate',%s) RETURNING link_id",
            (Jsonb(dict(source_id=str(source))),)).fetchone()['link_id']
    # The test constructor lives with the fetch fixtures and is also used by the
    # isolated system proof. It publishes a compiled stored Ask through its API.
    from tests.engine.JS.fetch_fixtures import publish_offer
    offer = publish_offer(jobs, turn, boot['report_id'], str(link))
    return ctx, offer, turn, boot


def service(jobs, resolver=None):
    return FetchService(jobs, runner_verified=True, resolver=resolver or (lambda *_: ['93.184.216.34']))


def test_duplicate_replay_precedes_network_and_preserves_one_job(jobs, offered):
    ctx, offer, _, _ = offered
    first = service(jobs).request_fetch(offer['link_id'], 'store_document', context=ctx, offer=offer)
    def unavailable(*_): raise AssertionError('duplicate must not resolve DNS')
    api = service(jobs, unavailable)
    same = api.request_fetch(offer['link_id'], 'store_document', context=ctx, offer=offer)
    newer = api.request_fetch(offer['link_id'], 'store_document', context=replace(ctx,request_id=uuid4()), offer=offer)
    assert same['request_id'] == newer['request_id'] == first['request_id']
    with jobs.connection() as db:
        assert db.execute('SELECT count(*) AS n FROM acq.fetch_request WHERE workspace_id=%s',(ctx.workspace_id,)).fetchone()['n'] == 1
        row = db.execute('SELECT processor_key,payload FROM ops.run WHERE id=%s',(first['root_run_id'],)).fetchone()
        assert row['processor_key'] == 'acq.fetch@2'
        assert row['payload']['window'] == 'snapshot:'+offer['snapshot_sha256']


def test_concurrent_clicks_have_one_receipt(jobs, offered):
    ctx, offer, _, _ = offered
    def click(_): return service(jobs).request_fetch(offer['link_id'],'store_document',context=replace(ctx,request_id=uuid4()),offer=offer)
    with ThreadPoolExecutor(max_workers=4) as workers:
        rows = list(workers.map(click, range(4)))
    assert len({r['request_id'] for r in rows}) == 1
    assert len({r['root_run_id'] for r in rows}) == 1


def test_failure_replay_does_not_create_retry_tree(jobs, offered):
    ctx, offer, _, _ = offered
    first = service(jobs).request_fetch(offer['link_id'],'store_document',context=ctx,offer=offer)
    jobs.cancel(UUID(first['root_run_id']), context=replace(ctx,request_id=uuid4()))
    replay = service(jobs).request_fetch(offer['link_id'],'store_document',context=replace(ctx,request_id=uuid4()),offer=offer)
    assert replay['request_id'] == first['request_id']


def test_receipt_and_job_roll_back_together(jobs, offered):
    ctx, offer, _, _ = offered
    with pytest.raises(RuntimeError, match='crash'):
        with jobs.connection() as db, db.transaction():
            service(jobs).request_fetch(offer['link_id'],'store_document',context=ctx,offer=offer,connection=db)
            raise RuntimeError('crash before commit')
    with jobs.connection() as db:
        assert db.execute('SELECT count(*) AS n FROM acq.fetch_request WHERE workspace_id=%s',(ctx.workspace_id,)).fetchone()['n'] == 0
        assert db.execute('SELECT count(*) AS n FROM ops.run WHERE workspace_id=%s',(ctx.workspace_id,)).fetchone()['n'] == 0


def test_foreign_or_inactive_user_cannot_replay(jobs, offered):
    ctx, offer, _, _ = offered
    api = service(jobs)
    assert api.request_fetch(offer['link_id'],'store_document',context=replace(ctx,user_id=uuid4()),offer=offer)['refusal_code'] == 'FORBIDDEN'
    with jobs.connection() as db:
        db.execute("UPDATE app.user_account SET status='disabled' WHERE id=%s",(ctx.user_id,))
    assert api.request_fetch(offer['link_id'],'store_document',context=ctx,offer=offer)['refusal_code'] == 'FORBIDDEN'


def test_mismatched_offer_scope_never_queues(jobs, offered):
    ctx, offer, _, _ = offered
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        service(jobs).request_fetch(offer['link_id'],'store_document',context=ctx,offer=offer | {'workspace_id':str(uuid4())})


def test_fetch_host_role_can_request_and_reopen_without_passage_access(jobs,offered,login,monkeypatch):
    from railway_engine.api.stream.store import Store
    from railway_engine.api.evidence.fetch_store import FetchStore
    from railway_engine.jobs import Jobs
    ctx,offer,_,_=offered
    url=login('rail_fetch_host');monkeypatch.setenv('RAIL_FETCH_DATABASE_URL',url)
    api=FetchStore(Store(url,url,str(ctx.workspace_id),str(ctx.user_id)))
    assert api.by_offer(offer['offer_id'],str(ctx.conversation_id)) is None
    receipt=service(Jobs(url)).request_fetch(offer['link_id'],'store_document',context=ctx,offer=offer)
    result=api.by_offer(offer['offer_id'],str(ctx.conversation_id))
    assert result['state']=='queued' and result['ask_again'] is None
    assert result==api.status(receipt['request_id'],str(ctx.conversation_id))
    with psycopg.connect(url) as db,pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.execute('SELECT text FROM doc.passage')


def test_offer_read_checks_owner_conversation_and_active_user(jobs,offered,login,monkeypatch):
    from railway_engine.api.stream.store import Store
    from railway_engine.api.evidence.fetch_store import FetchStore
    ctx,offer,_,_=offered
    url=login('rail_fetch_host');monkeypatch.setenv('RAIL_FETCH_DATABASE_URL',url)
    for workspace,user,conversation in [(uuid4(),ctx.user_id,ctx.conversation_id),
            (ctx.workspace_id,uuid4(),ctx.conversation_id),(ctx.workspace_id,ctx.user_id,uuid4())]:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            FetchStore(Store(url,url,str(workspace),str(user))).by_offer(offer['offer_id'],str(conversation))
    with jobs.connection() as db:
        db.execute("UPDATE app.user_account SET status='disabled' WHERE id=%s",(ctx.user_id,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        FetchStore(Store(url,url,str(ctx.workspace_id),str(ctx.user_id))).by_offer(offer['offer_id'],str(ctx.conversation_id))


def test_unknown_offer_and_user_message_link_cannot_be_enqueued(jobs,offered,login,monkeypatch):
    from railway_engine.api.stream.store import Store
    from railway_engine.api.evidence.fetch_store import FetchStore
    ctx,offer,_,_=offered
    url=login('rail_fetch_host');monkeypatch.setenv('RAIL_FETCH_DATABASE_URL',url)
    api=FetchStore(Store(url,url,str(ctx.workspace_id),str(ctx.user_id)))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        api.request(dict(conversation_id=str(ctx.conversation_id),request_id=str(uuid4()),offer_id=str(uuid4())))
    with jobs.connection() as db:
        link=db.execute("INSERT INTO acq.link_ref(url,host,origin,locator) VALUES ('https://public.example/private','public.example','user_message','{}') RETURNING link_id").fetchone()['link_id']
    assert service(jobs).request_fetch(link,'store_document',context=ctx,offer=offer)['refusal_code']=='NOT_A_KNOWN_REFERENCE'


def test_request_id_reuse_for_different_offer_is_conflict(jobs,offered):
    ctx,offer,_,_=offered
    service(jobs).request_fetch(offer['link_id'],'store_document',context=ctx,offer=offer)
    with pytest.raises(psycopg.errors.SerializationFailure):
        service(jobs).request_fetch(offer['link_id'],'store_document',context=ctx,offer=offer | {'offer_id':str(uuid4())})


def another_offer(jobs,offered,snapshot=None):
    from tests.engine.JS.fetch_fixtures import publish_offer
    ctx,first,_,boot=offered
    request=dict(conversation_id=str(ctx.conversation_id),report_id=boot['report_id'],
        client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Synthetic second answer'),selection=[],answer_to=None)
    with jobs.connection() as db:
        turn=db.execute('SELECT conv.stream_admit(%s,%s,%s) AS value',
            (Jsonb(dict(workspace_id=str(ctx.workspace_id),user_id=str(ctx.user_id))),Jsonb(request),
             datetime.now(UTC)+timedelta(seconds=45))).fetchone()['value']['context']
    return publish_offer(jobs,turn,boot['report_id'],first['link_id'],snapshot=snapshot)


def test_two_answers_share_capture_but_keep_their_own_ask_again(jobs,offered,login,monkeypatch):
    from railway_engine.api.stream.store import Store
    from railway_engine.api.evidence.fetch_store import FetchStore
    ctx,first,_,_=offered
    receipt=service(jobs).request_fetch(first['link_id'],'store_document',context=ctx,offer=first)
    second=another_offer(jobs,offered)
    duplicate=service(jobs).request_fetch(second['link_id'],'store_document',context=replace(ctx,request_id=uuid4()),offer=second)
    assert duplicate['request_id']==receipt['request_id']
    assert second['stored_ask_ref']!=first['stored_ask_ref']
    url=login('rail_fetch_host');monkeypatch.setenv('RAIL_FETCH_DATABASE_URL',url)
    api=FetchStore(Store(url,url,str(ctx.workspace_id),str(ctx.user_id)))
    # Publication is exercised by test_fetch_progress; this check isolates the
    # answer-local intent projection when the shared acquisition is ready.
    monkeypatch.setattr('railway_engine.api.evidence.fetch_store.read_progress',lambda *_:dict(
        state='parsed',terminal=True,message='Read',error_code=None,retry_after_ms=None,
        artifact_sha='a'*64,document_id=str(uuid4()),reading_id=str(uuid4())))
    for offer in (first,second):
        status=api.by_offer(offer['offer_id'],str(ctx.conversation_id))
        assert status['request_id']==receipt['request_id']
        assert status['ask_again']['action']==dict(kind='ask_patch',stored_ask_ref=offer['stored_ask_ref'],patch_ref=offer['patch_ref'])


def test_fresh_snapshot_has_a_separate_acquisition_identity(jobs,offered):
    from tests.engine.AP.fixtures import snapshot
    ctx,first,_,_=offered
    initial=service(jobs).request_fetch(first['link_id'],'store_document',context=ctx,offer=first)
    fresh=snapshot();fresh['observations'][0]['value_num']='999'
    second=another_offer(jobs,offered,fresh)
    assert second['snapshot_sha256']!=first['snapshot_sha256']
    result=service(jobs).request_fetch(second['link_id'],'store_document',context=replace(ctx,request_id=uuid4()),offer=second)
    assert result['root_run_id']!=initial['root_run_id']
