"""The strict provider projection never replaces canonical host validation."""
from copy import deepcopy
import importlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError

from .fixtures import ask

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def wire():
    assert importlib.util.find_spec('railway_engine.ask.wire'), 'planning wire module missing'
    return importlib.import_module('railway_engine.ask.wire')


def assert_strict(node, depth=0):
    assert not set(node) & {'oneOf', 'allOf', 'not', 'if', 'then', '$ref', 'x-optional', 'uniqueItems'}
    depth += node.get('type') in ('object', 'array')
    assert depth <= 10
    if node.get('type') == 'object':
        assert node['additionalProperties'] is False
        assert set(node['required']) == set(node['properties'])
        for child in node['properties'].values():
            assert_strict(child, depth)
    if 'items' in node:
        assert_strict(node['items'], depth)
    for child in node.get('anyOf', []):
        assert_strict(child, depth)


def test_all_tools_are_strict_and_sum_is_only_offered_across_time(wire):
    tools = wire.plan_tools(wire.OPERATIONS, phase='plan', second_choice='widget-edit')
    assert {t['name'] for t in tools} == {'submit_plan', 'ask_user', 'decline', 'report_not_held', 'catalogue_search', 'catalogue_coverage', 'wrong_skill'}
    for tool in tools:
        assert tool['strict'] is True
        assert tool['parameters']['type'] == 'object'
        assert_strict(tool['parameters'])
        assert '"aggregate"' not in json.dumps(tool['parameters'])
    assert [t['name'] for t in wire.plan_tools(wire.OPERATIONS, phase='lookup', second_choice='widget-edit')] == ['catalogue_search', 'wrong_skill']
    assert [t['name'] for t in wire.plan_tools(wire.OPERATIONS, phase='lookup')] == ['catalogue_search']
    statistic_tools=wire.plan_tools(('aggregate',))
    for tool in statistic_tools:
        def assert_no_sum(node):
            if isinstance(node,dict):
                props=node.get('properties',{})
                if props.get('op',{}).get('enum')==['aggregate']:
                    if props['across'].get('enum')==['geo']:
                        assert 'sum' not in props['fn']['enum']
                    else:
                        assert props['across']['enum']==['time']
                        assert 'sum' in props['fn']['enum']
                for value in node.values(): assert_no_sum(value)
            elif isinstance(node,list):
                for value in node: assert_no_sum(value)
        assert_no_sum(tool['parameters'])
    with pytest.raises(ValueError): wire.plan_tools(('unregistered_operation',))


@pytest.mark.parametrize('number', [1, 2])
def test_demo_roundtrip_validates_canonical_ask(wire, number):
    value = ask(number)
    args = {'ask': wire.encode_ask(value), 'patch': None, 'base_ref': None}
    schema = next(t['parameters'] for t in wire.plan_tools(wire.OPERATIONS) if t['name'] == 'submit_plan')
    Draft202012Validator(schema).validate(args)
    assert wire.decode_plan_call('submit_plan', args) == {'ask': value, 'patch': None, 'base_ref': None}
    args['ask']['measured_value'] = '99'
    with pytest.raises(ValueError):
        wire.decode_plan_call('submit_plan', args)


def test_patch_omission_clear_and_nested_assumption_roundtrip(wire):
    patch = {'geo_set': None, 'geos': []}
    encoded = wire.encode_patch(patch)
    ref = {'ask_id': '00000000-0000-4000-8000-000000000001', 'version': 1}
    assert wire.decode_plan_call('submit_plan', {'ask': None, 'patch': encoded, 'base_ref': ref})['patch'] == patch
    value = ask()
    value['assumptions'] = [{'code': 'CHOICE', 'text': 'Alternative', 'material': True, 'alternative': patch}]
    decoded = wire.decode_plan_call('submit_plan', {'ask': wire.encode_ask(value), 'patch': None, 'base_ref': None})
    assert decoded['ask'] == value


def test_partial_object_patch_preserves_other_fields(wire):
    from railway_engine.ask.compile import apply_patch
    patch = {'period': {'to': '2014'}}
    args = {'ask': None, 'patch': wire.encode_patch(patch),
            'base_ref': {'ask_id': '00000000-0000-4000-8000-000000000001', 'version': 1}}
    decoded = wire.decode_plan_call('submit_plan', args)['patch']
    assert decoded == patch
    assert apply_patch(ask(), decoded)['period'] == dict(ask()['period'], to='2014')


def test_followup_patch_can_replace_requested_reading(wire):
    from tests.engine.RL.intent_fixtures import requirement
    from railway_engine.ask.compile import apply_patch
    patch={'requested':[requirement('series')], 'outputs':[{'show':'series'}]}
    encoded=wire.encode_patch(patch)
    decoded=wire.decode_plan_call('submit_plan',dict(ask=None,patch=encoded,
        base_ref={'ask_id':'00000000-0000-4000-8000-000000000001','version':1}))['patch']
    assert apply_patch(ask(),decoded)['requested']==patch['requested']


def test_host_patch_encoder_does_not_silently_drop_unknown_properties(wire):
    with pytest.raises(ValidationError):
        wire.encode_patch({'period': {'to': '2014', 'misspelled': 'ignored'}})


@pytest.mark.parametrize('damage', ['empty', 'both', 'no_base', 'extra_base', 'invalid_ref', 'duplicate', 'unknown', 'missing', 'nonfinite'])
def test_invalid_submit_fails_closed(wire, damage):
    args = {'ask': wire.encode_ask(ask()), 'patch': None, 'base_ref': None}
    if damage == 'empty': args['ask'] = None
    if damage == 'both': args['patch'] = {'changes': [{'field': 'geo_set', 'value': None}]}
    if damage == 'no_base': args.update(ask=None, patch={'changes': [{'field': 'geo_set', 'value': None}]})
    if damage == 'extra_base': args['base_ref'] = {'ask_id': '00000000-0000-4000-8000-000000000001', 'version': 1}
    if damage == 'invalid_ref': args.update(ask=None, patch=wire.encode_patch({'geo_set': None}), base_ref={'ask_id': 'invalid', 'version': 1})
    if damage == 'duplicate':
        args.update(ask=None, base_ref={'ask_id': '00000000-0000-4000-8000-000000000001', 'version': 1},
                    patch={'changes': [{'field': 'geo_set', 'value': None}] * 2})
    if damage == 'unknown': args['ask']['steps'] = [{'op': 'aggregate', 'fn': 'sum', 'across': 'geo'}]
    if damage == 'missing': del args['ask']['period']['anchor']
    if damage == 'nonfinite': args['ask']['steps'] = [{'op': 'top_n', 'n': float('nan')}]
    with pytest.raises(ValueError):
        wire.decode_plan_call('submit_plan', args)


def test_questions_and_declines_have_bounded_distinct_options(wire):
    option = {'id': 'a', 'label': 'Annual series', 'patch': wire.encode_patch({'geo_set': None})}
    args = {'question': 'Which measure?', 'base_ask': wire.encode_ask(ask()), 'options': [option, dict(option, id='b')]}
    decoded = wire.decode_plan_call('ask_user', args)
    assert decoded['options'][0]['patch'] == {'geo_set': None}
    for options in ([], [option], [option, option], [dict(option, id=str(i)) for i in range(5)]):
        with pytest.raises(ValueError): wire.decode_plan_call('ask_user', dict(args, options=options))
    decline = {'reason': 'Not held', 'alternatives': [{'label': 'Hungary', 'ask': wire.encode_ask(ask())}]}
    assert wire.decode_plan_call('decline', decline)['alternatives'][0]['ask'] == ask()
    # A decline may honestly offer no alternative (refusal skill); the bound is at most four.
    assert wire.decode_plan_call('decline', dict(decline, alternatives=[]))['alternatives'] == []
    with pytest.raises(ValueError): wire.decode_plan_call('decline', dict(decline, alternatives=decline['alternatives']*5))


def test_lookup_canonical_uniqueness_and_wrong_skill(wire):
    assert wire.decode_plan_call('wrong_skill', {'skill_id': 'widget-edit'}, second_choice='widget-edit') == {'skill_id': 'widget-edit'}
    with pytest.raises(ValueError): wire.decode_plan_call('wrong_skill', {'skill_id': 'anything'})
    with pytest.raises(ValueError): wire.decode_plan_call('missing', {})
    args = dict(metric='rail.passengers', geos=['AT', 'AT'], geo_set=None, period_from='2010', period_to='2015', frequency='A')
    with pytest.raises(ValueError): wire.decode_plan_call('catalogue_coverage', args)


def test_strictifier_rejects_unknown_references_keywords_and_depth(wire):
    for schema in ({'$ref': 'https://untrusted.invalid/schema'}, {'type': 'string', 'unknown': True}):
        with pytest.raises(ValueError): wire.strict_schema(schema)
    deep = {'type': 'string'}
    for _ in range(11): deep = {'type': 'object', 'properties': {'child': deep}, 'required': ['child'], 'additionalProperties': False}
    with pytest.raises(ValueError): wire.strict_schema(deep)


def test_generated_tools_are_exact_projection(wire):
    for relative, expected in wire.generated_tools().items():
        assert (ROOT / relative).read_text() == expected
