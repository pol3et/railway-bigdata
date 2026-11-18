from copy import deepcopy
import json

import pytest

from railway_engine.ask.wire import OPERATIONS, encode_ask, plan_tools, planning_schema_sha256
from railway_engine.models import Profile
from railway_engine.models.composition import scripted_profile, record_matches, CRITICAL
from railway_engine.models.qualification import GatewayProbe, qualify
from railway_engine.models.transport import build_request, normalize_response
from tests.engine.AP.fixtures import ask


@pytest.mark.parametrize('adapter', ['chat', 'responses'])
def test_required_choice_is_literal_and_parallel_disabled(adapter):
    profile = Profile('course', 'synthetic', 'model', None, adapter=adapter)
    tools = plan_tools(OPERATIONS, phase='lookup', second_choice='widget-edit')
    payload = build_request(profile, [], tools, None, None, 2048, 'required')
    assert payload['tool_choice'] == 'required'
    assert payload['parallel_tool_calls'] is False
    actual = [tool['function'] if adapter == 'chat' else {k: v for k, v in tool.items() if k != 'type'} for tool in payload['tools']]
    assert actual == tools


@pytest.mark.parametrize('adapter', ['chat', 'responses'])
@pytest.mark.parametrize('arguments', ['{"skill_id":"widget-edit","skill_id":"widget-edit"}', '{"n":NaN}', '{"n":Infinity}'])
def test_provider_duplicate_or_nonfinite_json_rejected(adapter, arguments):
    profile = Profile('course', 'synthetic', 'model', None, adapter=adapter)
    call = {'name': 'wrong_skill', 'arguments': arguments}
    raw = {'output': [{'type': 'function_call', **call}]} if adapter == 'responses' else {'choices': [{'message': {'tool_calls': [{'function': call}]}}]}
    assert normalize_response(profile, raw)['validation_error']


@pytest.mark.parametrize('tool', ['submit_plan', 'ask_user', 'decline', 'wrong_skill', 'catalogue_search'])
def test_gateway_validates_each_required_tool_and_host_invariants(tool):
    from railway_engine.models import gateway
    assert hasattr(gateway, 'validate_tool_result'), 'shared gateway result validator missing'
    encoded = encode_ask(ask())
    args = {
        'submit_plan': {'ask': encoded, 'patch': None, 'base_ref': None},
        'ask_user': {'question': 'Which?', 'base_ask': encoded, 'options': [
            {'id': i, 'label': i, 'patch': {'changes': [{'field': 'geo_set', 'value': None}]}} for i in ('a', 'b')]},
        'decline': {'reason': 'Not held', 'alternatives': [{'label': 'Held scope', 'ask': encoded}]},
        'wrong_skill': {'skill_id': 'widget-edit'},
        'catalogue_search': {'lookups': [{'text': 'Hungary', 'kind': 'geo'}]},
    }[tool]
    tools = plan_tools(OPERATIONS, phase='lookup', second_choice='widget-edit') if tool in ('wrong_skill', 'catalogue_search') else plan_tools(OPERATIONS)
    gateway.validate_tool_result({'tool_call': {'name': tool, 'arguments': args}}, tools, 'required', None)
    for bad in ({}, {'tool_call': {'name': 'missing', 'arguments': {}}}, {'validation_error': 'multiple calls'}):
        with pytest.raises(ValueError): gateway.validate_tool_result(bad, tools, 'required', None)
    with pytest.raises(ValueError):
        gateway.validate_tool_result({'tool_call': {'name': tool, 'arguments': dict(args, forged=True)}}, tools, 'required', None)
    if tool == 'submit_plan':
        with pytest.raises(ValueError):
            gateway.validate_tool_result({'tool_call': {'name': tool, 'arguments': {'ask': None, 'patch': None, 'base_ref': None}}}, tools, 'required', None)


def test_forced_plan_qualification_has_schema_identity_and_preserves_legacy_admission():
    profile = scripted_profile()
    seen = []
    def probe(case, payload):
        seen.append((case, payload))
        return {'tool_call': {'name': 'submit_plan', 'arguments': {'ask': encode_ask(ask()), 'patch': None, 'base_ref': None}},
                'cost': {'settled': 0}, 'attempt_id': '00000000-0000-4000-8000-000000000001'}
    record = qualify(profile, probe, cases=['forced_plan'])
    assert record['outcomes']['forced_plan'] is True
    assert record['planning_schema_sha256'] == planning_schema_sha256()
    assert seen[0][1]['tool_choice'] == 'required'
    assert {'submit_plan', 'ask_user', 'decline', 'wrong_skill', 'catalogue_search'} <= {t['name'] for t in seen[0][1]['tools']}
    record['outcomes'].update({key: True for key in CRITICAL})
    assert record_matches(profile, record, planning=True)
    stale = dict(record, planning_schema_sha256='0' * 64)
    assert not record_matches(profile, stale, planning=True)
    assert record_matches(profile, stale)
    legacy = deepcopy(record)
    legacy.pop('planning_schema_sha256')
    legacy['outcomes'].pop('forced_plan')
    assert record_matches(profile, legacy)
    assert not record_matches(profile, legacy, planning=True)


@pytest.mark.parametrize('reply', [{}, {'tool_call': {'name': 'wrong_skill', 'arguments': {'skill_id': 'widget-edit'}}},
    {'tool_call': {'name': 'submit_plan', 'arguments': {}}}, {'validation_error': 'multiple calls'}])
def test_bad_plan_qualification_never_admits(reply):
    record = qualify(scripted_profile(), lambda *_: reply, cases=['forced_plan'])
    assert record['outcomes']['forced_plan'] is False


def test_gateway_probe_forced_plan_is_one_required_call():
    class Capture:
        from railway_engine.models.settings import load_settings
        settings = load_settings()
        profile = scripted_profile()
        calls = []
        def complete(self, *args, **kwargs):
            self.calls.append((args, kwargs))
            return {'tool_call': {'name': 'submit_plan', 'arguments': {'ask': encode_ask(ask()), 'patch': None, 'base_ref': None}}}
    gateway = Capture()
    record = qualify(gateway.profile, GatewayProbe(gateway, {'kind': 'agent', 'agent_run_id': 'test'}, max_output_tokens=2048), cases=['forced_plan'])
    assert record['outcomes']['forced_plan'] is True
    assert len(gateway.calls) == 1
    assert gateway.calls[0][1]['tool_choice'] == 'required'
    assert 'submit_plan' in gateway.calls[0][0][1][-1]['content']


@pytest.mark.parametrize('adapter', ['chat', 'responses'])
@pytest.mark.parametrize('count', [0, 2])
def test_adapter_requires_exactly_one_call_for_required_choice(adapter, count):
    from railway_engine.models.gateway import validate_tool_result
    profile = Profile('course', 'synthetic', 'model', None, adapter=adapter)
    call = dict(name='wrong_skill', arguments='{"skill_id":"widget-edit"}')
    raw = {'output': [{'type': 'function_call', **call}] * count} if adapter == 'responses' else {
        'choices': [{'message': {'tool_calls': [{'function': call}] * count}}]}
    parsed = normalize_response(profile, raw)
    with pytest.raises(ValueError):
        validate_tool_result(parsed, plan_tools(phase='lookup', second_choice='widget-edit'), 'required', None)
