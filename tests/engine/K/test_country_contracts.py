"""The structural geography budget is identical at both tool boundaries."""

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
    "tools/stats_query.model.schema.json", "tools/route_decision.model.schema.json", "schema/result.schema.json",
])
def test_forty_country_contract_boundary(name):
    selected = ("requested_geos",) if name.startswith("schema/") else ("geo", "geos")
    schemas = list(geo_arrays(json.loads((ROOT / "contracts" / name).read_text()), selected=selected))
    assert schemas
    for schema in schemas:
        validator = Draft202012Validator(schema)
        assert validator.is_valid([f"XX{i}" for i in range(40)])
        assert not validator.is_valid([f"XX{i}" for i in range(41)])
