import json
from pathlib import Path

from railway_engine.runtime.routing.model import route_schema


ROOT = Path(__file__).resolve().parents[3]


def test_route_contract_is_the_only_wire_shape():
    schema = json.loads((ROOT / 'contracts/tools/route_decision.model.schema.json').read_text())
    assert set(schema['required']) == {'skill_id', 'second_choice', 'lookups'}
    narrowed = route_schema(('statistics', 'refusal'))
    for name in ('skill_id', 'second_choice'):
        narrowed['properties'][name].pop('enum')
    assert narrowed == {k: v for k, v in schema.items() if k not in ('$schema', '$id', 'title')}


def test_selection_contract_records_model_shortlist_and_chain():
    schema = json.loads((ROOT / 'contracts/schema/skill.schema.json').read_text())['$defs']['Selection']
    properties = schema['properties']
    assert 'model' in properties['selected_by']['enum']
    assert properties['shortlist']['maxItems'] == 2
    assert properties['chain_index']['enum'] == [0, 1]
    assert 'const' not in properties['classifier_used']
