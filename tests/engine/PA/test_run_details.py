"""Saved receipts are scoped to the answer's owner, including rejected edits."""
from uuid import uuid4
import psycopg
import pytest
from railway_engine.approvals import apply_accepted
from .test_approval import proposal, decide


def details(h):
    return h.store._call('conv.stream_details', h.context, h.run)


@pytest.mark.parametrize('decision', ['accepted', 'rejected'])
def test_details_resolve_saved_approval_to_its_original_turn(h, decision):
    _, _, ctx, _, row = proposal(h)
    assert details(h)['approval']['status'] == 'pending'
    decide(h, row, decision)
    if decision == 'accepted':
        apply_accepted(h.conn, h.context, row['id'])
    receipt = details(h)['approval']
    assert receipt['status'] == decision
    assert receipt['version'] == (2 if decision == 'accepted' else None)
    assert receipt['applied'] == (decision == 'accepted')
    with pytest.raises(psycopg.errors.InsufficientPrivilege), h.conn.transaction():
        h.store._call('conv.stream_details', h.context | {'user_id': str(uuid4())}, h.run)


def test_named_guards_are_saved_once_and_cannot_be_forged_by_app_reader(h):
    ctx = h.ctx(1)
    for _ in range(2):
        h.store._call('conv.record_answer_guard', ctx, 'isolation_prefix', 'applied')
    h.store._call('conv.record_answer_guard', ctx, 'document_finalizer', 'blocked')
    receipts = details(h)
    assert receipts['guards'] == [dict(name='isolation_prefix', outcome='applied'),
                                  dict(name='document_finalizer', outcome='blocked')]
    assert receipts['calls'] == []
    with h.conn.transaction():
        h.conn.execute('SET LOCAL ROLE app_rw')
        assert details(h)==receipts
        h.conn.execute('RESET ROLE')
    with pytest.raises(psycopg.errors.InsufficientPrivilege), h.conn.transaction():
        h.conn.execute('SET LOCAL ROLE app_rw')
        h.store._call('conv.record_answer_guard', ctx, 'isolation_prefix', 'applied')
    with pytest.raises(psycopg.errors.InvalidParameterValue), h.conn.transaction():
        h.store._call('conv.record_answer_guard', ctx, 'model says safe', 'applied')


@pytest.mark.parametrize('status',['ok','rejected'])
def test_model_label_and_cost_come_from_the_turns_actual_ledger(h,status):
    from psycopg.types.json import Jsonb
    from tests.engine.EA.test_agentic_ledger import price, reserve
    ctx = h.ctx(1)
    price(h.conn)
    attempt = reserve(h.conn, ctx)
    assert attempt['admitted']
    call = details(h)['calls'][0]
    assert call == dict(model_id='agentic-synthetic', profile='hosted',
                        settled_micro_usd=None, reserved_micro_usd=20)
    h.conn.execute('SELECT ops.record_model_call(%s,%s)', (attempt['attempt_id'], Jsonb(dict(
        status=status, usage=dict(input=10,output=5,cached=0,cache_write=0,reasoning=0),latency_ms=17))))
    assert details(h)['calls'] == [call | dict(settled_micro_usd=15,reserved_micro_usd=0)]
    assert details(h)['guards'] == ([dict(name='model_output_contract',outcome='blocked')] if status=='rejected' else [])
    other = h.new_run(str(uuid4()))
    assert h.store._call('conv.stream_details', h.context, other)['calls'] == []
