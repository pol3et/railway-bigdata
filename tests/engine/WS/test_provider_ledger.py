"""Provider-specific limits cannot be bypassed by free calls or switching."""
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest

from .test_duckduckgo import SETTINGS
from .test_ledger import database, scenario, call, next_offer, reserve, settle


def policy_for(name='duckduckgo'):
    return dict(campaign_id='ddg-'+str(uuid4()), provider=name, concurrency=1, providers=dict(
        tavily=dict(session_searches=3, campaign_searches=25, campaign_credits=50, call_credits=2),
        duckduckgo=SETTINGS|dict(session_searches=2, campaign_searches=2)))


def activate(scenario, policy):
    db,c,ctx,p,o,a = scenario
    call(db,'ops.web_policy_set',c,policy)
    ctx,a = next_offer(db,c,ctx,p,a,same_session=False)
    return db,c,ctx,p,a


def test_free_reservation_and_usage_are_zero_and_replay_never_dispatches(scenario):
    db,c,ctx,p,a = activate(scenario,policy_for())
    r = reserve(db,c,a)
    assert r['provider'] == 'duckduckgo' and r['provider_config']['max_attempts'] == 2
    assert r['usage']['reserved_credits'] == 0
    final = settle(db,c,r,0)
    assert final['usage']['reported_credits'] == 0
    assert not reserve(db,c,a)['dispatch']
    provider = db.execute('SELECT provider FROM ops.external_call WHERE attempt_id=%s',(r['attempt_id'],)).fetchone()[0]
    assert provider == 'duckduckgo'
    view = call(db,'conv.web_search_read',c,{k:a[k] for k in ('conversation_id','report_id','offer_id')})
    assert view['budget']['provider'] == 'duckduckgo' and view['budget']['call_credits'] == 0
    assert view['budget']['campaign_searches_remaining'] == 1
    assert view['availability'] == 'available'


@pytest.mark.parametrize('same_session',[True,False])
def test_free_limits_count_attempts_in_conversation_and_across_conversations(scenario,same_session):
    policy = policy_for()
    policy['providers']['duckduckgo']['campaign_searches'] = 10 if same_session else 2
    db,c,ctx,p,a = activate(scenario,policy)
    for _ in range(2):
        settle(db,c,reserve(db,c,a),0,'provider_error')
        ctx,a = next_offer(db,c,ctx,p,a,same_session=same_session)
    with pytest.raises(psycopg.errors.ProgramLimitExceeded): reserve(db,c,a)


def test_provider_switch_invalidates_unspent_offer_and_keeps_limits_independent(scenario):
    policy = policy_for()
    db,c,ctx,p,a = activate(scenario,policy)
    for _ in range(2):
        settle(db,c,reserve(db,c,a),0)
        ctx,a = next_offer(db,c,ctx,p,a,same_session=True)
    unspent = dict(a)
    policy['provider'] = 'tavily'
    call(db,'ops.web_policy_set',c,policy)
    with pytest.raises(psycopg.errors.SerializationFailure): reserve(db,c,unspent)
    ctx,a = next_offer(db,c,ctx,p,a,same_session=True)
    paid = reserve(db,c,a)
    assert paid['provider'] == 'tavily' and paid['usage']['reserved_credits'] == 2
    settle(db,c,paid,2)
    policy['provider'] = 'duckduckgo'
    call(db,'ops.web_policy_set',c,policy)
    ctx,a = next_offer(db,c,ctx,p,a,same_session=True)
    with pytest.raises(psycopg.errors.ProgramLimitExceeded): reserve(db,c,a)


def test_free_provider_never_records_unknown_or_nonzero_charge(scenario):
    db,c,ctx,p,a = activate(scenario,policy_for())
    r = reserve(db,c,a)
    for credits in (None,1):
        with pytest.raises(psycopg.errors.InvalidParameterValue): settle(db,c,r,credits)
    assert settle(db,c,r,0)['usage']['usage_known']


@pytest.mark.parametrize('patch',[
    {'provider':'auto'}, {'concurrency':2},
    {'providers':{'duckduckgo':SETTINGS|dict(max_attempts=100)}},
    {'providers':{'duckduckgo':SETTINGS|dict(timeout_s=0)}},
    {'providers':{'duckduckgo':SETTINGS|dict(call_credits=1)}},
])
def test_invalid_provider_policy_is_rejected(scenario,patch):
    db,c,*_ = scenario
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        call(db,'ops.web_policy_set',c,policy_for()|patch)
