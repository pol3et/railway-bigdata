import psycopg
from psycopg.types.json import Jsonb
import pytest
from tests.engine.BR.test_reconciliation import stage, result, expire, decide


def test_runtime_cannot_bypass_expiry_wrapper(db):
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_agent_writer')
        for function in ['ops._record_model_call_before_reconciliation(uuid,jsonb)',
                         'ops._reserve_model_call_before_reconciliation(jsonb)']:
            assert not db.execute("SELECT has_function_privilege(current_user,%s,'EXECUTE')",(function,)).fetchone()[0]


@pytest.mark.parametrize('bad',[{'text':'answer'}, {'latency_ms':'10'}, {'usage':{'input':-1}}, {'status':'fabricated'}])
def test_receipt_rejects_extra_text_and_invalid_types(db,attempt,bad):
    with pytest.raises(psycopg.Error):
        stage(db,attempt,result(**bad))


def test_lost_reply_is_read_back_without_duplicate_money(db,ctx,attempt):
    receipt=stage(db,attempt)
    expire(attempt, db)
    from uuid import uuid4
    request=str(uuid4())
    # Commit succeeds; deliberately discard its reply. Retry is a read-back.
    decide(db,ctx,attempt,receipt['receipt_sha'],request_id=request)
    answer=decide(db,ctx,attempt,receipt['receipt_sha'],request_id=request)
    assert answer['settled']==130
    assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE model_call_id=%s AND kind='release'",(attempt[1]['attempt_id'],)).fetchone()==(1,)
