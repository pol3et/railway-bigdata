from copy import deepcopy

import pytest

from railway_engine.ask import wire
from .remaining_fixtures import normalized
from .test_wire import assert_strict


@pytest.mark.parametrize('denominator', [None, {'metric':'rail.passengers','from':{'heard':'passengers'}}])
def test_normalization_roundtrips_all_terminal_tools_within_ten_levels(denominator):
    value,_=normalized()
    value['normalization']['denominator']=deepcopy(denominator)
    value['assumptions']=[dict(code='CHOICE',text='Alternative',material=True,
                               alternative={'normalization':deepcopy(value['normalization'])})]
    encoded=wire.encode_ask(value)
    for tool in wire.plan_tools(wire.OPERATIONS): assert_strict(tool['parameters'])
    submit=dict(ask=encoded,patch=None,base_ref=None)
    assert wire.decode_plan_call('submit_plan',submit)['ask']==value
    decline=dict(reason='Choose an available alternative',alternatives=[{'label':'Alternative','ask':encoded}])
    assert wire.decode_plan_call('decline',decline)['alternatives'][0]['ask']==value
    options=[{'id':str(i),'label':'Choice','patch':wire.encode_patch({'normalization':None})} for i in range(2)]
    question=dict(question='Choose',base_ask=encoded,options=options)
    assert wire.decode_plan_call('ask_user',question)['base_ask']==value
    patch=wire.encode_patch({'normalization':None})
    ref={'ask_id':'00000000-0000-4000-8000-000000000001','version':1}
    assert wire.decode_plan_call('submit_plan',dict(ask=None,patch=patch,base_ref=ref))['patch']=={'normalization':None}


def test_half_a_denominator_is_not_decoded_as_a_complete_canonical_intent():
    value,_=normalized()
    args=dict(ask=wire.encode_ask(value),patch=None,base_ref=None)
    # The flattened wire saves a nesting level; both halves must agree on null.
    args['ask']['normalization']['value']['denominator_metric']='rail.passengers'
    with pytest.raises(ValueError): wire.decode_plan_call('submit_plan',args)
