"""Real PostgreSQL reservation, authorization, settlement and Keep."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import sys
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from infra.containers.test_support import migrated_test_database


@pytest.fixture(scope='module')
def database():
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        yield url


def call(db,name,c,p):
    return db.execute('SELECT '+name+'(%s,%s)',(Jsonb(c),Jsonb(p))).fetchone()[0]


@pytest.fixture
def scenario(database):
    with psycopg.connect(database,autocommit=True) as db:
        c=dict(workspace_id=str(db.execute('SELECT id FROM app.workspace LIMIT 1').fetchone()[0]),
            user_id=str(db.execute('SELECT id FROM app.user_account LIMIT 1').fetchone()[0]))
        boot=call(db,'conv.stream_bootstrap',c,dict(client_request_id=str(uuid4()),title='Web test'))
        req=boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Why?'),selection=[],answer_to=None)
        a=db.execute('SELECT conv.stream_admit(%s,%s,%s)',(Jsonb(c),Jsonb(req),datetime.now(UTC)+timedelta(seconds=45))).fetchone()[0]
        ctx=a['context']
        policy=json.loads((ROOT/'config/roles.yaml').read_text())['external_search']
        policy.update(campaign_id='test-'+str(uuid4()),provider='tavily')
        policy['providers']['tavily'].update(session_searches=3,campaign_credits=6)
        call(db,'ops.web_policy_set',c,policy)
        answer=dict(status='partial',reason=None,answer_type='passage',claims=[],verdicts=[],coverage=[],widget_refs=[],limitations=[],question=None,next_actions=[])
        query=dict(query='Austria railway freight 2008 2009',preferred_domains=['ec.europa.eu'],start_date=None,end_date=None)
        p=dict(source_run_id=a['run_id'],answer=answer,query=query,numbers_checked=True,retrieval_ok=True,passage_count=0,coverage_state='not_covered')
        offer=call(db,'conv.web_offer_put',ctx,p)
        answer['next_actions']=[dict(kind='search_web',label='Search the web',ref=offer['offer_id'])]
        db.execute('SELECT conv.stream_append(%s,%s,%s)',(Jsonb(ctx),Jsonb(dict(type='data-answer',part_id='a:'+a['run_id'],data=answer)),None))
        admission=c|boot|dict(offer_id=offer['offer_id'],offer_version=1,client_request_id=str(uuid4()),deadline_at=(datetime.now(UTC)+timedelta(seconds=20)).isoformat())
        yield db,c,ctx,p,offer,admission


def reserve(db,c,a): return call(db,'ops.web_reserve',c,a)


def settle(db,c,r,credits=2,status='empty',leads=None):
    return call(db,'ops.web_settle',c,dict(attempt_id=r['attempt_id'],status=status,leads=leads or [],
        reported_credits=credits,latency_ms=12,provider_result_count=len(leads or []),rejected_count=0,provider_request_id='recorded',error=None))


def test_contract_exists():
    assert (ROOT/'contracts/tools/web_search.host.schema.json').is_file(), 'typed web boundary missing'


def test_reservation_replay_and_changed_body_conflict(scenario):
    db,c,ctx,p,o,a=scenario
    r=reserve(db,c,a)
    assert r['dispatch'] and r['usage']['reserved_credits']==2
    assert not reserve(db,c,a)['dispatch']
    with pytest.raises(psycopg.errors.SerializationFailure): reserve(db,c,a|dict(offer_version=2))
    final=settle(db,c,r)
    assert final['usage']['reported_credits']==2
    assert settle(db,c,r)==final
    assert reserve(db,c,a)['status']=='empty'


def test_foreign_identity_denied_before_replay(scenario):
    db,c,ctx,p,o,a=scenario
    reserve(db,c,a)
    with pytest.raises(psycopg.errors.InsufficientPrivilege): reserve(db,c|dict(user_id=str(uuid4())),a)
    with pytest.raises(psycopg.errors.InsufficientPrivilege): reserve(db,c,a|dict(report_id=str(uuid4())))


def test_concurrent_offer_only_one_dispatch(database,scenario):
    db,c,ctx,p,o,a=scenario
    def run(_):
        with psycopg.connect(database) as conn: return reserve(conn,c,a)
    with ThreadPoolExecutor(max_workers=2) as pool: rows=list(pool.map(run,range(2)))
    assert sum(r['dispatch'] for r in rows)==1
    assert len({r['attempt_id'] for r in rows})==1


def test_unknown_charge_is_retained_and_scope_grants_are_narrow(scenario):
    db,c,ctx,p,o,a=scenario
    r=reserve(db,c,a)
    final=settle(db,c,r,None,'timeout')
    assert not final['usage']['usage_known'] and final['usage']['reserved_credits']==2
    view=call(db,'conv.web_search_read',c,{k:a[k] for k in ('conversation_id','report_id','offer_id')})
    assert view['budget']['campaign_remaining']==4
    db.execute('SET ROLE rail_web_executor')
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege): db.execute('SELECT * FROM conv.web_offer')
        with pytest.raises(psycopg.errors.InsufficientPrivilege): call(db,'conv.web_offer_put',ctx,p)
        with pytest.raises(psycopg.errors.InsufficientPrivilege): db.execute('SELECT * FROM stats.observation')
    finally: db.execute('RESET ROLE')


@pytest.mark.parametrize('patch',[dict(numbers_checked=False),dict(retrieval_ok=False),dict(passage_count=1),dict(coverage_state='source_failed'),dict(coverage_state='insufficient_evidence')])
def test_offer_requires_successful_empty_retrieval(scenario,patch):
    db,c,ctx,p,o,a=scenario
    assert call(db,'conv.web_offer_put',ctx,p|patch) is None


def test_keep_pending_and_idempotent(scenario):
    db,c,ctx,p,o,a=scenario
    r=reserve(db,c,a)
    lead=dict(lead_id=str(uuid4()),url='https://ec.europa.eu/rail',title='Rail',publisher='ec.europa.eu',published_at=None,date_basis='unknown',retrieved_at=datetime.now(UTC).isoformat(),snippet='Recorded lead',untrusted=True)
    settle(db,c,r,2,'ok',[lead])
    body={k:a[k] for k in ('conversation_id','report_id')}|dict(lead_id=lead['lead_id'],client_request_id=str(uuid4()))
    first=call(db,'acq.web_keep',c,body)
    assert first['state']=='pending_capture' and first['fetch_request_id'] is None
    assert call(db,'acq.web_keep',c,body)==first
    with pytest.raises(psycopg.errors.InsufficientPrivilege): call(db,'acq.web_keep',c,body|dict(lead_id=str(uuid4())))
    with pytest.raises(psycopg.errors.InsufficientPrivilege): call(db,'acq.web_keep',c|dict(user_id=str(uuid4())),body)


def test_executor_can_connect_but_cannot_reconcile_or_change_policy(scenario):
    db,c,ctx,p,o,a=scenario
    assert db.execute("SELECT has_database_privilege('rail_web_executor',current_database(),'CONNECT')").fetchone()[0]
    for signature in ('ops.web_policy_set(jsonb,jsonb)','ops.web_reconcile(jsonb,jsonb)','acq.web_keep(jsonb,jsonb)'):
        assert not db.execute("SELECT has_function_privilege('rail_web_executor',%s,'EXECUTE')",(signature,)).fetchone()[0]


def test_charge_overrun_stops_new_admission(scenario):
    db,c,ctx,p,o,a=scenario
    r=reserve(db,c,a);settle(db,c,r,3)
    boot=call(db,'conv.stream_bootstrap',c,dict(client_request_id=str(uuid4()),title='Second session'))
    req=boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Why?'),selection=[],answer_to=None)
    run=db.execute('SELECT conv.stream_admit(%s,%s,%s)',(Jsonb(c),Jsonb(req),datetime.now(UTC)+timedelta(seconds=45))).fetchone()[0]
    offer=call(db,'conv.web_offer_put',run['context'],p|dict(source_run_id=run['run_id']))
    answer=p['answer']|dict(next_actions=[dict(kind='search_web',ref=offer['offer_id'],label='Search the web')])
    db.execute('SELECT conv.stream_append(%s,%s,%s)',(Jsonb(run['context']),Jsonb(dict(type='data-answer',part_id='a:'+run['run_id'],data=answer)),None))
    with pytest.raises(psycopg.errors.ProgramLimitExceeded):reserve(db,c,a|boot|dict(offer_id=offer['offer_id'],client_request_id=str(uuid4())))


def next_offer(db,c,ctx,p,a,*,same_session):
    from railway_engine.runtime.lifecycle import terminal
    if same_session:
        db.execute('SELECT conv.stream_finish(%s,%s)',(Jsonb(ctx),Jsonb(terminal(ctx['agent_run_id'],'partial','answered'))))
        boot={k:a[k] for k in ('conversation_id','report_id')}
    else:boot=call(db,'conv.stream_bootstrap',c,dict(client_request_id=str(uuid4()),title='Other session'))
    req=boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Why?'),selection=[],answer_to=None)
    run=db.execute('SELECT conv.stream_admit(%s,%s,%s)',(Jsonb(c),Jsonb(req),datetime.now(UTC)+timedelta(seconds=45))).fetchone()[0]
    o=call(db,'conv.web_offer_put',run['context'],p|dict(source_run_id=run['run_id']))
    answer=p['answer']|dict(next_actions=[dict(kind='search_web',ref=o['offer_id'],label='Search the web')])
    db.execute('SELECT conv.stream_append(%s,%s,%s)',(Jsonb(run['context']),Jsonb(dict(type='data-answer',part_id='a:'+run['run_id'],data=answer)),None))
    return run['context'],a|boot|dict(offer_id=o['offer_id'],client_request_id=str(uuid4()))


def test_session_has_three_searches_and_old_offers_survive_new_answers(scenario):
    db,c,ctx,p,o,a=scenario
    first=reserve(db,c,a);settle(db,c,first,0,'cancelled')
    original=dict(a)
    for _ in range(2):
        ctx,a=next_offer(db,c,ctx,p,a,same_session=True)
        settle(db,c,reserve(db,c,a),0,'cancelled')
    assert reserve(db,c,original)['attempt_id']==first['attempt_id']
    ctx,a=next_offer(db,c,ctx,p,a,same_session=True)
    with pytest.raises(psycopg.errors.ProgramLimitExceeded):reserve(db,c,a)


def test_campaign_ceiling_and_missing_settlement_block_new_send(scenario):
    db,c,ctx,p,o,a=scenario
    one=reserve(db,c,a)
    ctx,other=next_offer(db,c,ctx,p,a,same_session=False)
    with pytest.raises(psycopg.errors.LockNotAvailable):reserve(db,c,other)
    settle(db,c,one,2)
    two=reserve(db,c,other);settle(db,c,two,2)
    ctx,third=next_offer(db,c,ctx,p,other,same_session=False)
    settle(db,c,reserve(db,c,third),2)
    ctx,fourth=next_offer(db,c,ctx,p,third,same_session=False)
    with pytest.raises(psycopg.errors.ProgramLimitExceeded):reserve(db,c,fourth)


def test_stale_policy_missing_parent_and_immutable_records(scenario):
    db,c,ctx,p,o,a=scenario
    policy=db.execute('SELECT ops._web_policy()').fetchone()[0]
    policy['providers']['tavily']['session_searches']=4
    call(db,'ops.web_policy_set',c,policy)
    with pytest.raises(psycopg.errors.SerializationFailure):reserve(db,c,a)
    with pytest.raises(psycopg.Error):db.execute('DELETE FROM conv.web_offer WHERE offer_id=%s',(o['offer_id'],))


def test_offer_without_matching_durable_parent_never_reserves(scenario):
    db,c,ctx,p,o,a=scenario
    boot=call(db,'conv.stream_bootstrap',c,dict(client_request_id=str(uuid4()),title='Unpublished answer'))
    req=boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Why?'),selection=[],answer_to=None)
    run=db.execute('SELECT conv.stream_admit(%s,%s,%s)',(Jsonb(c),Jsonb(req),datetime.now(UTC)+timedelta(seconds=45))).fetchone()[0]
    offer=call(db,'conv.web_offer_put',run['context'],p|dict(source_run_id=run['run_id']))
    request=a|boot|dict(offer_id=offer['offer_id'],client_request_id=str(uuid4()))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):reserve(db,c,request)
    assert db.execute('SELECT count(*) FROM ops.external_call WHERE offer_id=%s',(offer['offer_id'],)).fetchone()[0]==0


def test_conflicting_settlement_cannot_overwrite_receipt(scenario):
    db,c,ctx,p,o,a=scenario
    r=reserve(db,c,a);original=settle(db,c,r)
    with pytest.raises(psycopg.errors.SerializationFailure):settle(db,c,r,0)
    assert reserve(db,c,a)['usage']==original['usage']


def test_settlement_serializes_with_campaign_admission(database,scenario):
    db,c,ctx,p,o,a=scenario
    r=reserve(db,c,a)
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended('web-policy',0))")
        with psycopg.connect(database,autocommit=True) as other:
            other.execute("SET lock_timeout='50ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable):settle(other,c,r,3)
    assert settle(db,c,r,3)['usage']['reported_credits']==3


def test_reconciliation_appends_and_uses_latest_charge(scenario):
    db,c,ctx,p,o,a=scenario
    r=reserve(db,c,a);settle(db,c,r,None,'timeout')
    payload=dict(attempt_id=r['attempt_id'],status='empty',leads=[],reported_credits=1,latency_ms=12,
        provider_result_count=0,rejected_count=0,provider_request_id='billing-receipt',error=None)
    corrected=call(db,'ops.web_reconcile',c,payload)
    assert corrected['usage']['reported_credits']==1
    rows=db.execute('SELECT revision,receipt FROM ops.external_call_result WHERE attempt_id=%s ORDER BY revision',(r['attempt_id'],)).fetchall()
    assert len(rows)==2 and rows[0][1]['usage']['reported_credits'] is None
    view=call(db,'conv.web_search_read',c,{k:a[k] for k in ('conversation_id','report_id','offer_id')})
    assert view['budget']['campaign_remaining']==5


def test_runtime_ledger_refuses_superuser_configuration(database):
    from railway_engine.tools.web.ledger import Ledger
    with pytest.raises(ValueError,match='Superuser'):
        Ledger(database).reserve(dict(workspace_id=str(uuid4()),user_id=str(uuid4())))


@pytest.mark.parametrize('failure',[OSError,ValueError,KeyError,TypeError])
def test_missing_optional_web_configuration_preserves_checked_answer(database,monkeypatch,failure):
    import asyncio
    from tests.engine.RL.explanation_fixtures import exercise
    def unavailable(*args):raise failure('Optional web configuration unavailable')
    monkeypatch.setattr('railway_engine.tools.web.offers.public_query',unavailable)
    with psycopg.connect(database,autocommit=True) as db:
        ports,events,answer=asyncio.run(exercise(db))
    assert len(answer['claims'])==4
    assert answer['coverage'][0]['state']=='not_covered'
    assert ports.model_calls==0
    assert not any(a['kind']=='search_web' for a in answer['next_actions'])
