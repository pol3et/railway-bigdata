"""Campaign continuation uses real reserved/estimated money, never fake usage."""
from tests.engine.BR.test_reconciliation import attempt


def test_pending_and_expired_liability_remain_counted(db,ctx,attempt):
    from railway_engine.evaluation.checkpoint.defense import account_unknown_usage
    from tests.engine.BR.test_budget_recovery import aged
    ident=aged(db,attempt)
    row=dict(run_id=ctx['agent_run_id'],attempt_ids=[ident,attempt[1]['attempt_id']])
    receipt=account_unknown_usage(db,row)
    assert receipt['accounted'] is True
    assert receipt['amount_micro_usd']==1000
    assert {c['basis'] for c in receipt['calls']}=={'estimated','reserved_upper_bound'}
    assert db.execute('SELECT usage_known FROM ops.model_call WHERE id=%s',(ident,)).fetchone()[0] is False
    assert account_unknown_usage(db,row)['amount_micro_usd']==1000
    assert account_unknown_usage(db,dict(row,attempt_ids=['00000000-0000-0000-0000-000000000001']))['accounted'] is False
