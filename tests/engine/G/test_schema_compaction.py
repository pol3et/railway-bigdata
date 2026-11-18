from copy import deepcopy
import json

import pytest
from jsonschema import Draft202012Validator

from railway_engine.ask.wire import plan_tools, SUPPORTED_OPERATIONS
from railway_engine.models import Profile
from railway_engine.models.transport import build_request


def expand(schema):
    def visit(node):
        if isinstance(node, list): return [visit(v) for v in node]
        if not isinstance(node, dict): return node
        if '$ref' in node:
            assert set(node) == {'$ref'} and node['$ref'].startswith('#/$defs/')
            return visit(schema['$defs'][node['$ref'].removeprefix('#/$defs/')])
        return {k: deepcopy(v) if k in ('enum','const','default','examples') else visit(v)
                for k, v in node.items() if k != '$defs'}
    return visit(schema)


@pytest.mark.parametrize('adapter', ['chat', 'responses'])
def test_repeated_planning_schemas_compact_without_changing_constraints(adapter):
    profile = Profile('hosted', 'synthetic', 'model', None, adapter=adapter)
    tools = plan_tools(SUPPORTED_OPERATIONS)
    original = deepcopy(tools)
    request = build_request(profile, [], tools, None, None, 2048, 'required')
    compact = [t['function'] if adapter=='chat' else {k:v for k,v in t.items() if k!='type'}
               for t in request['tools']]
    assert len(json.dumps(compact)) < len(json.dumps(original)) // 2
    for before, after in zip(original, compact):
        assert after['parameters']['type'] == 'object'
        Draft202012Validator.check_schema(after['parameters'])
        assert expand(after['parameters']) == before['parameters']
        assert after | {'parameters': before['parameters']} == before
    assert tools == original
    assert request == build_request(profile, [], tools, None, None, 2048, 'required')


@pytest.mark.parametrize('adapter', ['chat', 'responses'])
def test_output_schema_compaction_preserves_literal_values(adapter):
    profile = Profile('hosted', 'synthetic', 'model', None, adapter=adapter)
    literal = {'type': 'literal', '$ref': 'not-a-reference', 'content': 'x'*300}
    child = dict(type='object', properties={'value': {'enum':[literal]}},
                 required=['value'], additionalProperties=False)
    schema = dict(type='object', properties={'a':child, 'b':deepcopy(child)},
                  required=['a','b'], additionalProperties=False)
    original = deepcopy(schema)
    payload = build_request(profile, [], None, schema, None, 20)
    actual = (payload['response_format']['json_schema']['schema'] if adapter=='chat'
              else payload['text']['format']['schema'])
    assert '$defs' in actual and expand(actual) == schema == original
    validator = Draft202012Validator(actual)
    validator.validate({'a':{'value':literal}, 'b':{'value':literal}})
    assert not validator.is_valid({'a':{'value':{}}, 'b':{'value':literal}})


def test_existing_reference_scope_and_small_schema_are_unchanged():
    from railway_engine.models.schema import compact_schema
    for schema in (
        {'type':'object', 'properties':{'x':{'type':'string'}}},
        {'type':'object', 'properties':{'x':{'$ref':'#/$defs/x'}}, '$defs':{'x':{'type':'string'}}},
        {'$id':'https://example.invalid/schema', 'type':'object', 'properties':{}},
    ):
        assert compact_schema(schema) == schema
        assert compact_schema(schema) is not schema


def test_planning_qualification_pins_compacted_provider_schemas():
    from hashlib import sha256
    from railway_engine.ask.wire import _schemas, planning_schema_sha256
    from railway_engine.models.schema import compact_schema
    expected = {name:compact_schema(schema) for name,schema in _schemas(SUPPORTED_OPERATIONS).items()}
    assert planning_schema_sha256() == sha256(json.dumps(expected, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
