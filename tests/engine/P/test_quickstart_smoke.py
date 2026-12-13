"""Explicit scenarios script intent and consume tool-returned evidence only."""
import json
from pathlib import Path

import pytest
from jsonschema import validate
from railway_engine.bootstrap.smoke import Transport

ROOT = Path(__file__).resolve().parents[3]


def invoke(transport, history=(), choice=None, messages=()):
    payload = dict(input=[*messages, *[dict(type='function_call_output',output=json.dumps(i)) for i in history]])
    if choice:
        payload['tool_choice'] = dict(type='function',name=choice)
    result = transport(None,payload)['tool_call']
    validate(result['arguments'],json.loads((ROOT/f"contracts/tools/{result['name']}.model.schema.json").read_text()))
    return result


def test_scenario_is_explicit_and_never_inferred_from_question():
    with pytest.raises(ValueError,match='scenario'):
        Transport('guess')
    call=invoke(Transport('documents'),choice='route_decision',messages=[dict(role='user',content='Passenger kilometres')])
    assert call['arguments']['skill_id']=='document-question'
    assert invoke(Transport('statistics'),choice='route_decision')['arguments']['skill_id']=='statistics'


def test_document_scenario_uses_returned_passage_and_handle():
    transport=Transport('documents')
    assert transport(None,dict(input=[],tool_choice='required'))['tool_call']['name']=='docs_search'
    assert invoke(transport)['name']=='docs_search'
    passage='00000000-0000-0000-0000-000000000001'
    hits=dict(result=dict(data=dict(hits=[dict(passage_id=passage)])))
    assert invoke(transport,[hits])['arguments']['passage_id']==passage
    read=dict(result=dict(handle='00000000-0000-0000-0000-000000000002',data={}))
    assert invoke(transport,[hits,read])['arguments']['handle']==read['result']['handle']


def test_statistics_summary_copies_only_supplied_fact_forms():
    from railway_engine.runtime.loop.summary import form_segments
    facts=dict(facts=[dict(id='fact-1')],forms=dict(point=form_segments('point')))
    call=invoke(Transport('statistics'),choice='summary_draft',messages=[dict(role='user',content=json.dumps(facts))])
    assert call['arguments']['sentences']==[dict(fact_id='fact-1',form='point',segments=facts['forms']['point'])]


def test_statistics_plan_compiles_with_the_quickstart_question():
    """A smoke origin absent from the advertised question must fail compilation."""
    from railway_engine.ask.catalogue import ReferenceData
    from railway_engine.ask.compile import compile_ask
    from railway_engine.ask.wire import decode_plan_call
    from tests.engine.AP.fixtures import snapshot, TERRITORIES

    question = ("Compare annual rail passenger-km in Hungary and Austria from 2010 to 2014; "
                "show both series and each country's change.")
    transport = Transport('statistics')
    assert invoke(transport)['name'] == 'catalogue_search'
    call = invoke(transport)
    value = decode_plan_call(call['name'], call['arguments'])['ask']
    plan = compile_ask(value, snapshot(), question=question,
                       reference=ReferenceData(territories=TERRITORIES))
    assert plan.geos == ('HU', 'AT')
    assert (plan.period_from, plan.period_to) == ('2010', '2014')
    assert plan.step_types == ('cross_section',)
