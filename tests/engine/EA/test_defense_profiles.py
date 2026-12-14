"""R9 profile admission preserves the independent case/receipt boundary."""
import json
from pathlib import Path
import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[3]

@pytest.mark.parametrize('profile',['course','hosted','openai-compatible'])
def test_final_freeze_admits_explicit_live_identity(profile):
    schema=json.loads((ROOT/'contracts/schema/evaluation-freeze.schema.json').read_text())
    Draft202012Validator(schema['properties']['model_identity']).validate(dict(profile=profile,model_id='independently-configured'))

def test_scripted_cannot_open_final_identity():
    schema=json.loads((ROOT/'contracts/schema/evaluation-freeze.schema.json').read_text())
    assert list(Draft202012Validator(schema['properties']['model_identity']).iter_errors(dict(profile='scripted',model_id='scripted-test')))
