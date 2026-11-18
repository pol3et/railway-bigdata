"""Execution and result boundaries cap geography; routing does not bind it."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parents[3]


def geo_arrays(value, key=None, selected=("geo", "geos", "requested_geos")):
    if isinstance(value, dict):
        if key in selected and value.get("type") == "array":
            yield value
        for child, item in value.items():
            yield from geo_arrays(item, child, selected)
    elif isinstance(value, list):
        for item in value:
            yield from geo_arrays(item, selected=selected)


@pytest.mark.parametrize("name", [
    "tools/stats_query.model.schema.json", "schema/result.schema.json",
])
def test_forty_country_contract_boundary(name):
    selected = ("requested_geos",) if name == "schema/result.schema.json" else ("geo", "geos")
    schemas = list(geo_arrays(json.loads((ROOT / "contracts" / name).read_text()), selected=selected))
    assert schemas
    for schema in schemas:
        validator = Draft202012Validator(schema)
        assert validator.is_valid([f"XX{i}" for i in range(40)])
        assert not validator.is_valid([f"XX{i}" for i in range(41)])


def test_route_only_selects_a_skill_and_requests_lookup_candidates():
    schema=json.loads((ROOT/'contracts/tools/route_decision.model.schema.json').read_text())
    assert not list(geo_arrays(schema))
    assert set(schema['properties']) == {'skill_id','second_choice','lookups'}
    validator=Draft202012Validator(schema)
    value=dict(skill_id='statistics',second_choice=None,lookups=[dict(kind='geo_set',text='Europe')])
    assert validator.is_valid(value)
    assert not validator.is_valid(value | dict(geos=['HU']))
