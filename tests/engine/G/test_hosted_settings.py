"""Dummy credentials only. No test opens the owner's environment file."""
import json

import pytest

from railway_engine.models import settings
from railway_engine.models.transport import build_request, normalize_response


def test_file_loader_uses_alias_without_evaluating_or_exposing_it(tmp_path,capsys):
    assert hasattr(settings,'load_hosted_environment'), 'Hosted file loader missing'
    credential='dummy-credential-$(touch /never-run)-`false`'
    file=tmp_path/'dummy.txt'
    file.write_text('IGNORED=value\n# comment\nOPENAI_KEY="'+credential+'"\n')
    env=settings.load_hosted_environment({'RAIL_HOSTED_ENV_FILE':str(file)})
    assert env['RAIL_HOSTED_API_KEY']==credential
    profile=settings.profile_from_environment('hosted',environ=env)
    assert profile.api_key==credential and credential not in repr(profile)
    assert credential not in str(capsys.readouterr())


def test_explicit_environment_and_primary_file_name_win(tmp_path):
    assert hasattr(settings,'load_hosted_environment'), 'Hosted file loader missing'
    file=tmp_path/'dummy.txt'
    file.write_text('OPENAI_KEY=alias\nRAIL_HOSTED_API_KEY=primary\nRAIL_HOSTED_MODEL=must-not-override-config\n')
    base={'RAIL_HOSTED_ENV_FILE':str(file)}
    assert settings.load_hosted_environment(base)['RAIL_HOSTED_API_KEY']=='primary'
    assert settings.load_hosted_environment(base | {'RAIL_HOSTED_API_KEY':'explicit'})['RAIL_HOSTED_API_KEY']=='explicit'
    assert settings.load_hosted_environment(base | {'RAIL_HOSTED_API_KEY':''})['RAIL_HOSTED_API_KEY']==''
    assert 'RAIL_HOSTED_MODEL' not in settings.load_hosted_environment(base)


def test_loader_failure_never_quotes_secret_line(tmp_path,capsys):
    assert hasattr(settings,'load_hosted_environment'), 'Hosted file loader missing'
    file=tmp_path/'dummy.txt'
    file.write_text('RAIL_HOSTED_API_KEY="dummy-must-not-appear\n')
    with pytest.raises(settings.ModelUnavailable) as error:
        settings.load_hosted_environment({'RAIL_HOSTED_ENV_FILE':str(file)})
    assert 'dummy-must-not-appear' not in str(error.value)
    assert 'dummy-must-not-appear' not in str(capsys.readouterr())


@pytest.mark.parametrize('effort',['low','medium','high'])
def test_effort_loads_and_responses_adapter_sends_it(effort):
    assert hasattr(settings,'profile_from_environment'), 'Environment profile composition missing'
    profile=settings.profile_from_environment('hosted',environ={'RAIL_HOSTED_MODEL':'gpt-6-luna','RAIL_HOSTED_REASONING_EFFORT':effort})
    assert build_request(profile,[],None,None,None,512)['reasoning']=={'effort':effort}
    assert settings.load_settings().data['profiles']['hosted']['reasoning_effort_env']=='RAIL_HOSTED_REASONING_EFFORT'


def test_default_effort_omitted_and_invalid_or_chat_effort_is_typed():
    profile=settings.Profile('hosted','test','test',None,adapter='responses')
    assert 'reasoning' not in build_request(profile,[],None,None,None,512)
    with pytest.raises(settings.ModelUnavailable):
        settings.Profile('hosted','test','test',None,adapter='responses',reasoning_effort='max')
    with pytest.raises(settings.ModelUnavailable,match='Responses'):
        build_request(settings.Profile('course','test','test',None,reasoning_effort='medium'),[],None,None,None,512)


def test_responses_cache_write_usage_comes_from_documented_input_details():
    profile=settings.Profile('hosted','test','test',None,adapter='responses')
    result=normalize_response(profile,{'output':[{'type':'message','content':[{'type':'output_text','text':'ok'}]}],
        'usage':{'input_tokens':100,'input_tokens_details':{'cached_tokens':20,'cache_write_tokens':5},'output_tokens':10}})
    assert result['usage']['cache_write']==5


def test_responses_requests_serial_tools_and_standard_pricing_tier():
    profile=settings.Profile('hosted','openai','gpt-6-luna',None,adapter='responses')
    payload=build_request(profile,[],[{'name':'x','parameters':{'type':'object'}}],None,None,1024)
    assert payload['parallel_tool_calls'] is False
    assert payload['service_tier']=='default'


def test_rate_card_effective_time_is_when_it_is_provisioned():
    from datetime import UTC, datetime
    assert hasattr(settings,'rate_card_from_config'), 'Rate provisioning clock missing'
    before=datetime.now(UTC)
    rate=settings.rate_card_from_config()
    assert before<=datetime.fromisoformat(rate['valid_from'])<=datetime.now(UTC)
    assert 'verified 2026-11-16' in rate['source_note']


def test_responses_reasoning_items_survive_the_tool_round_trip():
    profile=settings.Profile('hosted','openai','gpt-6-luna',None,adapter='responses')
    items=[{'type':'reasoning','id':'rs_test','summary':[]},
        {'type':'function_call','id':'fc_test','call_id':'call_test','name':'lookup','arguments':'{}','status':'completed'}]
    reply=normalize_response(profile,{'output':items})
    assert reply['provider_items']==items
    history=[{'role':'assistant','provider_items':reply['provider_items'],'tool_calls':[]},
        {'role':'tool','tool_call_id':'call_test','content':'{}'}]
    payload=build_request(profile,history,None,None,None,1024)
    assert payload['input']==items+[{'type':'function_call_output','call_id':'call_test','output':'{}'}]


def test_existing_turn_budget_remains_unchanged_outside_live_scope():
    assert settings.budget_limits_from_environment({})['run_cap_micro_usd']==20000
    assert settings.budget_limits_from_environment({'RAIL_MODEL_BUDGET_SCOPE':'b-xchain-live'})['run_cap_micro_usd']==100000
