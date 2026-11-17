"""The model receives strict planning tools, never source cells or render authority."""
from copy import deepcopy
import json
import pytest
from railway_engine.ask.wire import plan_tools,encode_ask,decode_plan_call
from railway_engine.runtime.loop.planning import metadata
from tests.engine.AP.fixtures import ask


def test_statistics_history_keeps_handles_and_claims_without_replaying_cells():
    from railway_engine.runtime.loop.service import model_result
    claims=[{'text':'checked template','value_refs':[{'handle':'h_analysis'}]}]
    payload={'ok':True,'handle':'h_stats','row_count':1000,'data':[{'untrusted':'source text'}]*1000}
    result=model_result('stats_query',payload,{'railway/facts':['big']*1000,'railway/claims':claims})
    assert result['result']['handle']=='h_stats' and result['metadata']['railway/claims']==claims
    assert len(json.dumps(result))<400 and 'untrusted' not in json.dumps(result)
    assert len(payload['data'])==1000


def test_render_projection_retains_the_committed_identity():
    from railway_engine.runtime.loop.service import model_result
    result=model_result('render_widget',{'ok':True,'data':{'widget_id':'w','version':2,'cells':['large']}},{})
    assert result['result']['data']=={'widget_id':'w','version':2}


def test_checked_native_handle_is_never_a_model_render_argument():
    tools=plan_tools()
    assert not {'render_widget','stats_query','analyze','final_answer'} & {t['name'] for t in tools}


def test_checked_stage_requests_strict_schema_adherence():
    for tool in plan_tools():
        assert tool['strict'] is True
        assert tool['parameters']['additionalProperties'] is False


@pytest.mark.parametrize('key',['claims','widget_refs','render_tables'])
def test_final_schema_cannot_supply_unchecked_claims_or_widgets(key):
    value=dict(ask=encode_ask(ask()),patch=None,base_ref=None)
    with pytest.raises(ValueError):decode_plan_call('submit_plan',value|{key:[]})


def test_provider_schema_removes_unsupported_keywords_but_pins_the_handle():
    from railway_engine.runtime.loop.service import strict_parameters
    schema=strict_parameters({'type':'object','properties':{'handle':{'type':'string','const':'h_native'},'per':{'type':'array','uniqueItems':True,'items':{'type':'string'}}},'required':['handle','per'],'additionalProperties':False})
    assert schema['properties']['handle']['enum']==['h_native']
    assert 'uniqueItems' not in schema['properties']['per']


def test_analysis_model_cannot_replace_group_keys_with_country_values():
    from jsonschema import ValidationError
    value=ask();value['steps'][0]['by']=['HU','AT']
    with pytest.raises((ValueError,ValidationError)):
        decode_plan_call('submit_plan',dict(ask=encode_ask(value),patch=None,base_ref=None))


def test_metadata_projection_excludes_numeric_values_and_source_bodies():
    source=dict(metrics=[{'id':'m'}],observations=[{'value_num':'999999'}],captures=[{'text':'ATTACK'}])
    before=deepcopy(source)
    assert metadata(source)=={'metrics':[{'id':'m'}]}
    assert source==before


def test_planning_metadata_omits_internal_series_and_compiler_policy_rows():
    source=dict(metrics=[dict(id='m',metric_key='rail.passengers',label='Rail passengers',
        status='accepted',recorded_at='internal',review_action_id='internal')],
        series=[dict(id=str(i),dimensions={'geo':'AT'},internal_payload='x'*1000) for i in range(1000)],
        policies=[{'scope':{'compiler_only':True}}],rules=[{'conditions':{'compiler_only':True}}])
    projected=metadata(source)
    assert projected['metrics']==[dict(id='m',metric_key='rail.passengers',label='Rail passengers')]
    assert not {'series','policies','rules'} & projected.keys()
    assert len(json.dumps(projected))<200
