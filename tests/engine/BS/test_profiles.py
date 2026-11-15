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
