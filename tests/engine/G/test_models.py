"""Contract behavior without live model calls or inferred capabilities."""
import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

@pytest.fixture
def models():
    assert (ROOT/'src/railway_engine/models/__init__.py').exists(), 'Missing model gateway'
    return importlib.import_module('railway_engine.models')


def test_batch_role_uses_own_queue_setting(models):
    config = models.load_settings(ROOT/'config/roles.yaml')
    queues = {config.role(role)['queue'] for role in ['judge','triage','match.propose','label.prelabel']}
    assert len(queues) == 4
    assert config.role('analyst')['queue'] not in queues
    assert config.role('extract_claims')['label'] == 'doc.claim_extract'
    with pytest.raises(ValueError):
        config.role('parse_vision')


def test_unqualified_profile_not_analyst(models):
    profile = models.Profile('course','synthetic','m','family', capabilities={})
    with pytest.raises(models.ModelUnavailable, match='qualification'):
        profile.check('analyst')
    profile.capabilities.update(tool_calling=True, named_tool_choice=True)
    profile.check('analyst')
    with pytest.raises(models.ModelUnavailable, match='image'):
        profile.check('doc.claim_extract', images=['tiny'])


def test_independent_family_required_for_prelabels(models):
    profile = models.Profile('hosted','synthetic','m','same', capabilities={})
    for evaluated in [None,'same']:
        with pytest.raises(models.ModelUnavailable, match='family'):
            profile.check('label.prelabel', evaluated_family=evaluated)
    profile.check('label.prelabel', evaluated_family='different')
    with pytest.raises(models.ModelUnavailable, match='family'):
        profile.check('judge', evaluated_family='same')


def test_qualification_is_observed_and_unconfigured_is_null(models):
    record = models.qualify(models.Profile('course','synthetic','m','f'), None)
    for key in ['named_tool_choice','forced_final','forced_route','repeat_prefix',
                'json_schema','image_input','tool_calling']:
        assert record['outcomes'][key] is None
    assert record['qualified_at']
    def probe(case, payload):
        if case == 'image_input':
            raise TimeoutError()
        if case in ['named_tool_choice','forced_final','forced_route']:
            return {'tool_call':{'name':payload['name'],'arguments':{'ok':True}}}
        if case == 'json_schema':
            return {'output':{'ok':True}}
        return {'output':'ok', 'usage':{'cached':0}, 'latency':3, 'ttft':None}
    record = models.qualify(models.Profile('course','synthetic','m','f'), probe)
    assert record['outcomes']['named_tool_choice'] is True
    assert record['outcomes']['forced_final'] is True
    assert record['outcomes']['image_input'] is False
    assert record['outcomes']['observed_prefix_caching'] is False


def test_provider_adapters_preserve_unknown_usage(models):
    from railway_engine.models.transport import normalize_response, build_request
    profile = models.Profile('hosted','synthetic','m','f', adapter='responses')
    body = build_request(profile, [{'role':'user','content':'hi'}], None, None, None, 50)
    assert body['max_output_tokens'] == 50
    parsed = normalize_response(profile, {'id':'r1','output':[{'type':'message',
              'content':[{'type':'output_text','text':'hello'}]}]})
    assert parsed['output'] == 'hello'
    assert parsed['usage'] is None
    parsed = normalize_response(profile, {'id':'r2','output':[{'type':'function_call',
             'name':'final_answer','arguments':'{"ok":true}','call_id':'x'}],
             'usage':{'input_tokens':10,'output_tokens':5}})
    assert parsed['tool_call']['name'] == 'final_answer'
    assert parsed['usage']['cached'] is None
    assert parsed['usage']['reasoning'] is None


def test_health_does_not_failover_inside_a_task(models):
    health = models.Health()
    for _ in range(3):
        health.record(ok=False, now=1)
    assert not health.available(now=2)
    assert health.available(now=122)
    health.record(ok=True, now=122)
    health.record(ok=False, timeout=True, now=123)
    health.record(ok=False, timeout=True, now=124)
    assert not health.available(now=125)


def test_qualification_cli_records_profiles_without_live_claims(models, tmp_path):
    from railway_engine.models.cli import main

    out = tmp_path/'qualification'
    assert main(['qualify','--profiles','course,hosted','--out',str(out)]) == 2
    import json
    for name in ['course','hosted']:
        record = json.loads((out/f'{name}.json').read_text())
        assert record['profile'] == name
        assert record['outcomes']['forced_route'] is None
        assert record['outcomes']['image_input'] is None


def test_profile_selection_honors_role_order_and_family(models):
    settings = models.load_settings()
    course = models.Profile('course','synthetic','m','same',capabilities={'tool_calling':True,'named_tool_choice':True})
    hosted = models.Profile('hosted','synthetic','m','different',capabilities={'tool_calling':True,'named_tool_choice':True})
    selection = models.select_profile('label.prelabel',settings,[course,hosted],evaluated_family='same')
    assert selection['profile'] is hosted
    assert selection['fallback'] is True
    assert selection['announcement']


def test_responses_adapter_translates_tool_history(models):
    from railway_engine.models.transport import build_request
    profile = models.Profile('hosted','synthetic','m','f',adapter='responses')
    history = [{'role':'assistant','content':None,'tool_calls':[{'id':'call_1','type':'function',
                    'function':{'name':'lookup','arguments':'{"q":"x"}'}}]},
               {'role':'tool','tool_call_id':'call_1','content':'{"value":"1"}'}]
    payload = build_request(profile,history,None,None,None,10)
    assert payload['input'] == [{'type':'function_call','call_id':'call_1','name':'lookup','arguments':'{"q":"x"}'},
                               {'type':'function_call_output','call_id':'call_1','output':'{"value":"1"}'}]


def test_family_identity_is_normalized(models):
    profile = models.Profile('hosted','synthetic','m','Same ',capabilities={})
    with pytest.raises(models.ModelUnavailable,match='family'):
        profile.check('label.prelabel',evaluated_family='same')
