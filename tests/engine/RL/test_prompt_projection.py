import json


def test_statistics_history_keeps_handles_and_claims_without_replaying_cells():
    from railway_engine.runtime.loop.service import model_result
    claims = [{'text': 'checked template', 'value_refs': [{'handle': 'h_analysis'}]}]
    payload = {'ok': True, 'handle': 'h_stats', 'row_count': 1000,
               'data': [{'untrusted': 'large source text'}] * 1000,
               'render_tables': {'captures': ['publisher bytes']}}
    result = model_result('stats_query', payload, {'railway/facts': ['big'] * 1000, 'railway/claims': claims})
    assert result['result']['handle'] == 'h_stats'
    assert result['metadata']['railway/claims'] == claims
    assert len(json.dumps(result)) < 400
    assert 'untrusted' not in json.dumps(result)
    assert len(payload['data']) == 1000


def test_render_projection_retains_the_committed_identity():
    from railway_engine.runtime.loop.service import model_result
    result = model_result('render_widget', {'ok': True, 'handle': 'h_widget', 'data': {'widget_id': 'w', 'version': 2, 'cells': ['large']}}, {})
    assert result['result']['data'] == {'widget_id': 'w', 'version': 2}


def test_checked_native_handle_is_the_only_chart_target_offered_to_model():
    from types import SimpleNamespace
    from railway_engine.runtime.loop.service import planning_definitions
    tools=planning_definitions(SimpleNamespace(recipe='difference',period_from='2010',period_to='2023'),{'handle':'h_native'}, {'handle':'h_analysis'}, [])
    assert [t['name'] for t in tools]==['render_widget']
    assert tools[0]['parameters']['properties']['handle']['enum']==['h_native']


def test_checked_stage_requests_strict_schema_adherence():
    from types import SimpleNamespace
    from railway_engine.runtime.loop.service import planning_definitions
    tools=planning_definitions(SimpleNamespace(recipe='difference',period_from='2010',period_to='2023'),{'handle':'h_native'},None,[])
    assert tools[0]['strict'] is True


def test_final_schema_only_allows_the_checked_claim_templates_and_widget():
    from types import SimpleNamespace
    import pytest
    from jsonschema import validate, ValidationError
    from railway_engine.runtime.loop.service import planning_definitions
    draft=dict(status='completed',reason=None,answer_type='comparison',claims=[],verdicts=[],coverage=[],widget_refs=[dict(widget_id='w',version=1)],limitations=[],question=None,next_actions=[])
    tool=planning_definitions(SimpleNamespace(recipe='difference'),None,None,[{'widget_id':'w','version':1}],final_draft=draft)[0]
    assert tool['strict'] is True
    validate(draft,tool['parameters'])
    with pytest.raises(ValidationError):validate(draft|{'widget_refs':[dict(widget_id='other',version=1)]},tool['parameters'])


def test_provider_schema_removes_unsupported_keywords_but_pins_the_handle():
    from railway_engine.runtime.loop.service import strict_parameters
    schema=strict_parameters({'type':'object','properties':{'handle':{'type':'string','const':'h_native'},'per':{'type':'array','uniqueItems':True,'items':{'type':'string'}}},'required':['handle','per'],'additionalProperties':False})
    assert schema['properties']['handle']['enum']==['h_native']
    assert 'uniqueItems' not in schema['properties']['per']


def test_analysis_model_cannot_replace_group_keys_with_country_values():
    from types import SimpleNamespace
    from railway_engine.runtime.loop.service import planning_definitions
    from jsonschema import validate,ValidationError
    import pytest
    scope=SimpleNamespace(recipe='difference',period_from='2010',period_to='2023')
    schema=planning_definitions(scope,{'handle':'h_native'},None,[])[0]['parameters']
    args=dict(handle='h_native',recipe='difference',from_period='2010',to_period='2023',base_period=None,left_row_id=None,right_row_id=None,per=['HU','AT'])
    with pytest.raises(ValidationError):validate(args,schema)


def test_native_lookup_uses_the_already_verified_catalogue_binding():
    from types import SimpleNamespace
    from railway_engine.runtime.loop.service import planning_definitions
    scope=SimpleNamespace(recipe='lookup',metric_id='rail.passenger_km',binding_id='binding',geos=('DE',),frequency='A',period_from='2014',period_to='2014')
    tools=planning_definitions(scope,None,None,[])
    assert [t['name'] for t in tools]==['stats_query']
