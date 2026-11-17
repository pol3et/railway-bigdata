import pytest

from .test_gateway import gateway
from railway_engine.runtime.routing.model import route_schema


def test_rejected_route_retains_settled_receipt_for_turn_accounting(db, gateway):
    model,ref,_=gateway
    model.transport=lambda profile,payload: dict(tool_call=dict(name='route_decision',
        arguments=dict(skill_id='not-offered',second_choice=None,lookups=[])),
        usage=dict(input=10,cached=0,cache_write=0,output=1,reasoning=None))
    tools=[dict(name='route_decision',description='Choose a skill',strict=True,parameters=route_schema(('refusal',)))]
    with pytest.raises(ValueError) as caught:
        model.complete('eval.case',[],tools,None,None,ref,'batch',tool_choice='route_decision')
    error=caught.value
    row=db.execute("SELECT m.id,m.status,s.amount_micro_usd FROM ops.model_call m JOIN ops.spend_entry s ON s.model_call_id=m.id AND s.kind='settlement'").fetchone()
    assert str(row[0])==str(error.model_attempt_id) and row[1]=='rejected'
    assert error.model_cost['settled']==row[2]==13
