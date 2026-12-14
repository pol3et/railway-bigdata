from .test_gateway import gateway


def test_provider_and_ledger_share_the_expanded_reasoning_allowance(db,gateway):
    obj,ref,calls=gateway
    obj.profile.adapter='responses'
    obj.profile.reasoning_effort='medium'
    result=obj.complete('eval.case',[{'role':'user','content':'hello'}],None,None,None,ref,'batch')
    assert calls[0]['max_output_tokens']==10240
    reserved=db.execute("SELECT (params->>'max_output_tokens')::integer FROM ops.admin_action "
        "WHERE action='model_attempt_started' AND request_id=%s",(result['attempt_id'],)).fetchone()[0]
    assert reserved==calls[0]['max_output_tokens']
    assert result['cost']['settled']==130
