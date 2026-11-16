"""Selection is explicit; synthetic files never contain owner credentials."""
import importlib.util
import json
from pathlib import Path

import pytest
from railway_engine.models.settings import ModelUnavailable, budget_limits_from_environment


def composition():
    assert importlib.util.find_spec('railway_engine.models.composition'), 'Profile resolver missing'
    from railway_engine.models import composition
    return composition


def course_env():
    return dict(RAIL_MODEL_PROFILE='course', RAIL_COURSE_BASE_URL='https://course.example/v1',
                RAIL_COURSE_MODEL='Qwen-test', RAIL_COURSE_API_KEY='synthetic',
                RAIL_COURSE_INPUT_TOKEN_UPPER_BOUND='4096', RAIL_COURSE_MODEL_REVISION='r1',
                RAIL_COURSE_SERVER_REVISION='s1', RAIL_COURSE_TEMPLATE_REVISION='t1')


def test_only_selected_file_is_opened(tmp_path):
    c = composition()
    course = tmp_path/'course.txt'
    course.write_text('\n'.join(k+'='+v for k,v in course_env().items() if k != 'RAIL_MODEL_PROFILE'))
    env = {'RAIL_MODEL_PROFILE':'course','RAIL_COURSE_ENV_FILE':str(course),'RAIL_HOSTED_ENV_FILE':str(tmp_path/'missing')}
    profile = c.resolve_profile(env)
    assert profile.name == 'course' and profile.adapter == 'chat' and profile.model_id == 'Qwen-test'
    assert profile.capabilities['input_token_upper_bound'] == 4096
    hosted = tmp_path/'hosted.txt'; hosted.write_text('OPENAI_KEY=synthetic')
    env.update(RAIL_MODEL_PROFILE='hosted',RAIL_HOSTED_ENV_FILE=str(hosted),RAIL_COURSE_ENV_FILE=str(tmp_path/'missing'))
    profile = c.resolve_profile(env)
    assert profile.adapter == 'responses' and profile.model_id == 'gpt-6-luna' and profile.reasoning_effort == 'low'


@pytest.mark.parametrize('key', ['RAIL_COURSE_API_KEY','RAIL_COURSE_MODEL','RAIL_COURSE_BASE_URL','RAIL_COURSE_INPUT_TOKEN_UPPER_BOUND'])
def test_empty_explicit_value_refuses(key):
    with pytest.raises(ModelUnavailable): composition().resolve_profile(course_env() | {key:''})


@pytest.mark.parametrize('name', ['','other','local_qwen','scripted'])
def test_nonlive_or_unknown_profile_refuses_resolution(name):
    with pytest.raises(ModelUnavailable): composition().resolve_profile(course_env(),profile_name=name)


@pytest.mark.parametrize('text', ['RAIL_COURSE_API_KEY=a\nRAIL_COURSE_API_KEY=b', 'RAIL_COURSE_API_KEY="unterminated',
                                 'RAIL_COURSE_API_KEY="a" trailing', 'RAIL_COURSE_API_KEY='+('x'*65536)])
def test_invalid_file_is_sanitized(tmp_path,text):
    file = tmp_path/'synthetic.txt'; file.write_text(text)
    env = course_env(); env.pop('RAIL_COURSE_API_KEY'); env['RAIL_COURSE_ENV_FILE']=str(file)
    with pytest.raises(ModelUnavailable) as error: composition().resolve_profile(env)
    assert text not in str(error.value)


def test_shell_text_is_literal_and_explicit_empty_shadows_file(tmp_path):
    file = tmp_path/'synthetic.txt'; file.write_text('RAIL_COURSE_API_KEY="$(false)-`false`"')
    env = course_env(); env.pop('RAIL_COURSE_API_KEY'); env['RAIL_COURSE_ENV_FILE']=str(file)
    assert composition().resolve_profile(env).api_key == '$(false)-`false`'
    with pytest.raises(ModelUnavailable): composition().resolve_profile(env | {'RAIL_COURSE_API_KEY':''})


@pytest.mark.parametrize('url', ['http://course.example/v1','https://user:password@course.example/v1','https://course.example/v1?key=x','https://course.example/v1#x'])
def test_bad_endpoints_fail_closed(url):
    with pytest.raises(ModelUnavailable): composition().resolve_profile(course_env() | {'RAIL_COURSE_BASE_URL':url})


def test_course_http_opt_in_and_normalized_suffix():
    p = composition().resolve_profile(course_env() | {'RAIL_COURSE_ALLOW_HTTP':'1','RAIL_COURSE_BASE_URL':'http://course.example/v1/chat/completions/'})
    assert p.base_url == 'http://course.example/v1' and p.allow_http
    with pytest.raises(ModelUnavailable):
        composition().resolve_profile({'RAIL_MODEL_PROFILE':'hosted','RAIL_HOSTED_BASE_URL':'http://host.example/v1','RAIL_HOSTED_API_KEY':'synthetic'})


def test_supplied_caps_win_and_invalid_run_cap_refuses():
    env = dict(RAIL_MODEL_BUDGET_SCOPE='owner-scope',RAIL_MODEL_SCOPE_CAP_MICRO_USD='20000',RAIL_MODEL_RUN_CAP_MICRO_USD='7000')
    assert budget_limits_from_environment(env)['run_cap_micro_usd'] == 7000
    for value in ('0','20001','garbage'):
        with pytest.raises(ModelUnavailable): budget_limits_from_environment(env | {'RAIL_MODEL_RUN_CAP_MICRO_USD':value})


def test_legacy_profile_entry_cannot_copy_identity_from_stale_record():
    from railway_engine.models.settings import profile_from_environment
    # Compatibility consumers must use the same independently resolved identity.
    with pytest.raises(ModelUnavailable):
        profile_from_environment('course',environ=course_env(),record={
            'profile':'course','provider':'forged','model_id':'Qwen-test','model_revision':'copied-from-record',
            'family':'forged','outcomes':{'tool_calling':True,'named_tool_choice':True}})


def rate_scope():
    return dict(RAIL_MODEL_BUDGET_SCOPE='rates-test',RAIL_MODEL_SCOPE_CAP_MICRO_USD='20000',
                RAIL_MODEL_RUN_CAP_MICRO_USD='7000')


def test_hosted_admission_uses_manifest_without_rate_override():
    from railway_engine.models.cli import require_live_configuration
    profile=composition().resolve_profile({'RAIL_MODEL_PROFILE':'hosted','RAIL_HOSTED_API_KEY':'synthetic'})
    rate=require_live_configuration(profile,rate_scope())
    assert (rate['provider_profile'],rate['model_id'])==('hosted','gpt-6-luna')
    assert rate['input_micro_usd_per_million']==100000


@pytest.mark.parametrize('model', ['Qwen-test', 'another-course-model'])
def test_course_default_admits_reviewed_zero_basis(model):
    from railway_engine.models.cli import require_live_configuration
    profile = composition().resolve_profile(course_env() | {'RAIL_COURSE_MODEL': model})
    rate = require_live_configuration(profile, rate_scope())
    assert rate['model_id'] == model and rate['provider_profile'] == 'course'
    assert all(rate[key] == 0 for key in rate if key.endswith('_micro_usd_per_million'))
    assert 'no-charge basis:' in rate['source_note']
    assert not profile.allow_http


def test_reviewed_course_override_allows_explicit_free_basis(tmp_path):
    from railway_engine.models.cli import require_live_configuration
    card=tmp_path/'reviewed-course.json'
    card.write_text(json.dumps(dict(provider_profile='course',model_id='Qwen-test',version='reviewed-test',
        verified_on='2026-11-16',source_note='Synthetic reviewed fixture',no_charge_basis='Test-only free endpoint',
        input_micro_usd_per_million=0,cached_micro_usd_per_million=0,
        cache_write_micro_usd_per_million=0,output_micro_usd_per_million=0)))
    rate=require_live_configuration(composition().resolve_profile(course_env()),rate_scope() | {'RAIL_MODEL_RATE_CARD':str(card)})
    assert rate['output_micro_usd_per_million']==0
    assert 'Test-only free endpoint' in rate['source_note']


def test_explicit_rate_override_never_falls_back_for_wrong_profile_or_model(tmp_path):
    from railway_engine.models.cli import require_live_configuration
    card=tmp_path/'wrong.json'
    original=Path(__file__).resolve().parents[3]/'config/models/gpt-6-luna.rate.json'
    for changes in ({}, {'provider_profile':'course'}):
        card.write_text(json.dumps(json.loads(original.read_text()) | changes))
        with pytest.raises(ModelUnavailable,match='matching reviewed'):
            require_live_configuration(composition().resolve_profile(course_env()),rate_scope() | {'RAIL_MODEL_RATE_CARD':str(card)})
    with pytest.raises(ModelUnavailable):
        require_live_configuration(composition().resolve_profile(course_env()),rate_scope() | {'RAIL_MODEL_RATE_CARD':str(tmp_path/'absent')})


def test_course_task_passes_rates_and_requires_qualification(monkeypatch):
    import asyncio
    from railway_engine.runtime.loop.ports import open_ports, TurnFailure
    for key in tuple(__import__('os').environ):
        if key.startswith('RAIL_'): monkeypatch.delenv(key)
    for key,value in course_env().items() | rate_scope().items(): monkeypatch.setenv(key,value)
    for key in ('RAIL_API_DATABASE_URL','RAIL_EVIDENCE_DATABASE_URL','RAIL_WORKSPACE_DATABASE_URL','RAIL_MODEL_SOURCE_ID','RAIL_RAW_ROOT'):
        monkeypatch.setenv(key,'unreachable-test-only')
    async def task():
        async with open_ports({},asyncio.Event(),float('inf')):
            pytest.fail('Unqualified course task admitted')
    with pytest.raises(TurnFailure) as error: asyncio.run(task())
    assert error.value.code=='MODEL_UNQUALIFIED'
    assert 'rate basis not configured' not in str(error.value)



def test_task_options_select_rates_independently_of_ambient_profile(tmp_path,monkeypatch):
    import asyncio
    import os
    from railway_engine.runtime.loop.ports import open_ports, TurnFailure, ModelOptions
    for key in tuple(os.environ):
        if key.startswith('RAIL_'): monkeypatch.delenv(key)
    card=tmp_path/'reviewed-course.json'
    card.write_text(json.dumps(dict(provider_profile='course',model_id='Qwen-test',version='reviewed-test',
        verified_on='2026-11-16',source_note='Synthetic fixture',no_charge_basis='Test-only endpoint',
        input_micro_usd_per_million=0,cached_micro_usd_per_million=0,
        cache_write_micro_usd_per_million=0,output_micro_usd_per_million=0)))
    env=course_env() | rate_scope() | {'RAIL_MODEL_PROFILE':'hosted','RAIL_MODEL_RATE_CARD':str(card)}
    for key,value in env.items(): monkeypatch.setenv(key,value)
    for key in ('RAIL_API_DATABASE_URL','RAIL_EVIDENCE_DATABASE_URL','RAIL_WORKSPACE_DATABASE_URL','RAIL_MODEL_SOURCE_ID','RAIL_RAW_ROOT'):
        monkeypatch.setenv(key,'unreachable-test-only')
    options=ModelOptions('course',tmp_path/'missing-qualification',
        {'budget_scope':'trusted-task','scope_cap_micro_usd':1000,'run_cap_micro_usd':500},'trusted-trial')
    async def task():
        async with open_ports({},asyncio.Event(),float('inf'),model_options=options):
            pytest.fail('Unqualified task admitted')
    with pytest.raises(TurnFailure) as error: asyncio.run(task())
    # Correct selected rates pass; the next gate refuses the absent qualification.
    assert error.value.code=='MODEL_UNQUALIFIED'
    monkeypatch.delenv('RAIL_MODEL_RATE_CARD')
    with pytest.raises(TurnFailure) as error: asyncio.run(task())
    assert error.value.code=='MODEL_UNQUALIFIED'


@pytest.mark.parametrize('changes', [
    {'provider_profile': 'hosted'},
    {'input_micro_usd_per_million': 1},
    {'no_charge_basis': ''},
])
def test_course_template_rejects_paid_hosted_or_unreviewed_basis(tmp_path, changes):
    from railway_engine.models.settings import rate_card_from_config
    source = Path(__file__).resolve().parents[3] / 'config/models/course.rate.json'
    card = tmp_path / 'invalid.json'
    card.write_text(json.dumps(json.loads(source.read_text()) | changes))
    with pytest.raises(ModelUnavailable, match='matching reviewed'):
        rate_card_from_config(card, profile=composition().resolve_profile(course_env()))
